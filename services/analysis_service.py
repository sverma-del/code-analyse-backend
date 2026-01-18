import os
import zipfile
import re
from openai import AsyncOpenAI
from tortoise import Tortoise
from models.projects import Project, FileMetadata, ProjectStatus, CodeChunk
from langchain_text_splitters import Language, RecursiveCharacterTextSplitter
from dotenv import load_dotenv

from services.progress_manager import get_progress_manager
from .metadata_extractor import extract_metadata_by_extension


load_dotenv(override=True)

# --- Configuration & Constants ---
IGNORE_DIRS = {'.git', 'node_modules', '__pycache__', 'venv', '.venv', 'dist', 'build', 'target', 'bin', 'obj'}
ENTRY_POINTS = {'main.py', 'app.py', 'index.js', 'server.js', 'src/main.ts', 'main.go', 'Cargo.toml', 'pom.xml'}

# Mapping config files to Languages
CONFIG_MAP = {
    'package.json': 'JavaScript/TypeScript',
    'requirements.txt': 'Python',
    'pyproject.toml': 'Python',
    'pom.xml': 'Java',
    'build.gradle': 'Java',
    'composer.json': 'PHP',
    'go.mod': 'Go',
    'Cargo.toml': 'Rust',
    'Gemfile': 'Ruby',
    'mix.exs': 'Elixir',
    'pubspec.yaml': 'Dart',
    'Dockerfile': 'Docker',
}

# Mapping extensions to LangChain Splitters
EXTENSION_TO_LANG = {
    '.py': Language.PYTHON,
    '.js': Language.JS,
    '.ts': Language.TS,
    '.tsx': Language.TS,
    '.jsx': Language.JS,
    '.java': Language.JAVA,
    '.go': Language.GO,
    '.rs': Language.RUST,
    '.rb': Language.RUBY,
    '.php': Language.PHP,
    '.cs': Language.CSHARP,
    '.cpp': Language.CPP,
    '.c': Language.C,
    '.html': Language.HTML,
    # '.sql': Language.SQL,
}

client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))

# --- Intelligence Helpers ---

def detect_framework_and_endpoints(file_contents: str, extension: str):
    """
    Scans code for framework markers and API endpoints across various languages.
    """
    framework = None
    endpoints = []
    content_lower = file_contents.lower()

    # 1. Python Detection
    if extension == ".py":
        if "fastapi" in content_lower:
            framework = "FastAPI"
            endpoints = re.findall(r'@app\.(get|post|put|delete|patch)\(["\'](.+?)["\']\)', file_contents)
        elif "flask" in content_lower:
            framework = "Flask"
            endpoints = re.findall(r'@app\.route\(["\'](.+?)["\']', file_contents)
        elif "django" in content_lower:
            framework = "Django"

    # 2. JS / TS Detection
    elif extension in [".js", ".ts", ".tsx", ".jsx"]:
        if "express" in content_lower:
            framework = "Express"
            endpoints = re.findall(r'app\.(get|post|put|delete)\(["\'](.+?)["\']', file_contents)
        elif "@nestjs" in content_lower:
            framework = "NestJS"
            endpoints = re.findall(r'@(Get|Post|Put|Delete)\(["\'](.+?)["\']\)', file_contents)

    # 3. Java Detection
    elif extension == ".java":
        if "@springbootapplication" in content_lower or "@restcontroller" in content_lower:
            framework = "Spring Boot"
            endpoints = re.findall(r'@(Get|Post|Put|Delete)Mapping\(["\'](.+?)["\']\)', file_contents)

    # 4. Go Detection
    elif extension == ".go":
        if "gin" in content_lower:
            framework = "Gin"
            endpoints = re.findall(r'\.(GET|POST|PUT|DELETE)\(["\'](.+?)["\']', file_contents)

    # 5. PHP Detection
    elif extension == ".php":
        if "laravel" in content_lower or "route::" in content_lower:
            framework = "Laravel"
            endpoints = re.findall(r'Route::(get|post|put|delete)\(["\'](.+?)["\']', file_contents)

    # 6. Ruby Detection
    elif extension == ".rb":
        if "sinatra" in content_lower:
            framework = "Sinatra"
            endpoints = re.findall(r'(get|post|put|delete)\s+["\'](.+?)["\']\s+do', file_contents)

    # 7. C# (.NET) Detection
    elif extension == ".cs":
        if "microsoft.aspnetcore" in content_lower:
            framework = "ASP.NET Core"
            endpoints = re.findall(r'\[(HttpGet|HttpPost|HttpPut|HttpDelete)\(["\'](.+?)["\']\)\]', file_contents)

    return framework, endpoints

def identify_chunk_type(text: str, extension: str):
    """
    Language-agnostic logic type identification.
    """
    stripped = text.strip()
    # Patterns for different languages
    if re.match(r'^(class|public class|private class|struct|enum)\s+\w+', stripped):
        return "Class/Structure"
    if re.match(r'^(def|func|function|public|private|async function)\s+\w+', stripped):
        return "Function/Method"
    if "=>" in stripped or "->" in stripped:
        return "Arrow Function/Lambda"
    return "Code Block"

import re
import os

def detect_api_routes(content: str, extension: str) -> bool:
    """
    Detect if file contains API route definitions
    """
    if extension == ".py":
        # FastAPI/Flask patterns
        patterns = [
            r'@(?:app|router)\.(get|post|put|delete|patch)',
            r'@app\.route',
            r'class.*\((?:.*APIView.*)\)',  # Django REST
        ]
        return any(re.search(pattern, content, re.IGNORECASE) for pattern in patterns)
    
    elif extension in [".js", ".ts", ".jsx", ".tsx"]:
        # Express/NestJS patterns
        patterns = [
            r'(?:app|router)\.(get|post|put|delete|patch)\(',
            r'@(Get|Post|Put|Delete|Patch)\(',
            r'express\(\)',
        ]
        return any(re.search(pattern, content, re.IGNORECASE) for pattern in patterns)
    
    elif extension == ".java":
        # Spring patterns
        patterns = [
            r'@(GetMapping|PostMapping|PutMapping|DeleteMapping|RequestMapping)',
            r'@RestController',
        ]
        return any(re.search(pattern, content) for pattern in patterns)
    
    elif extension == ".go":
        # Gin/Fiber patterns
        patterns = [
            r'\.(GET|POST|PUT|DELETE)\(',
            r'http\.HandleFunc',
        ] 
        return any(re.search(pattern, content) for pattern in patterns) 
    return False 


def detect_db_models(content: str, extension: str) -> bool:
    """ Detect if file contains database model definitions """
    if extension == ".py":
        # Django, SQLAlchemy, Tortoise patterns 
        patterns = [
            r'class\s+\w+\(.*Model.*\)',
            r'class\s+\w+\(.*BaseModel.*\)',
            r'from.*models import',
            r'db\.Model',
            r'Column\(',
        ]
        return any(re.search(pattern, content, re.IGNORECASE) for pattern in patterns)
    
    elif extension in [".js", ".ts", ".jsx", ".tsx"]: 
        # Sequelize, TypeORM, Mongoose patterns 
        patterns = [
            r'new Schema\(',
            r'@Entity\(',
            r'sequelize\.define',
            r'@Column\(',
        ]
        return any(re.search(pattern, content, re.IGNORECASE) for pattern in patterns)
    
    elif extension == ".java":
        # JPA/Hibernate patterns
        patterns = [
            r'@Entity',
            r'@Table',
            r'@Column',
        ]
        return any(re.search(pattern, content) for pattern in patterns)
    
    elif extension == ".go":
        # GORM patterns
        return 'gorm.Model' in content
        
    return False

def detect_auth_code(content: str) -> bool:
    """ Detect authentication-related code """
    auth_keywords = [
        'authenticate', 'authorization', 'jwt', 'token', 'login', 'logout', 
        'password', 'hash', 'bcrypt', 'oauth', 'session', 'credentials', 
        'auth_user', 'current_user', 'verify_token', 'get_current_user'
    ]
    content_lower = content.lower()
    return any(keyword in content_lower for keyword in auth_keywords)

def is_config_file(relative_path: str) -> bool:
    """ Check if file is a configuration file """
    config_files = [
        'config.py', 'settings.py', 'configuration.py', 'config.js', 'config.ts', 
        '.env', '.env.example', 'application.properties', 'application.yml', 
        'appsettings.json', 'web.config', 'package.json', 'pyproject.toml', 
        'requirements.txt', 'Cargo.toml', 'go.mod', 'pom.xml', 'build.gradle'
    ]
    filename = os.path.basename(relative_path).lower()
    return filename in [f.lower() for f in config_files]

def is_entry_point(relative_path: str, content: str) -> bool:
    """ Detect if file is an application entry point """
    filename = os.path.basename(relative_path)
    
    # Common entry point filenames
    entry_files = [
        'main.py', 'app.py', '__main__.py', 'run.py', 'index.js', 'server.js', 
        'app.js', 'main.js', 'index.ts', 'server.ts', 'app.ts', 'main.ts', 
        'Main.java', 'Application.java', 'main.go', 'main.rs',
    ]
    
    if filename in entry_files:
        return True
        
    # Check for common entry point patterns
    entry_patterns = [
        r'if __name__ == ["\']__main__["\']', # Python
        r'app\.listen\(',                     # Node.js
        r'public static void main\(',         # Java
        r'func main\(',                       # Go
        r'fn main\(',                         # Rust
    ]
    return any(re.search(pattern, content) for pattern in entry_patterns)

def count_endpoints(content: str, extension: str) -> int:
    """ Count number of API endpoints in a file """
    count = 0
    if extension == ".py":
        # FastAPI/Flask
        patterns = [
            r'@(?:app|router)\.(get|post|put|delete|patch)\(',
            r'@app\.route\(',
        ]
        for pattern in patterns:
            count += len(re.findall(pattern, content, re.IGNORECASE))
    
    elif extension in [".js", ".ts", ".jsx", ".tsx"]:
        # Express/NestJS
        patterns = [
            r'(?:app|router)\.(get|post|put|delete|patch)\(',
            r'@(Get|Post|Put|Delete|Patch)\(',
        ]
        for pattern in patterns:
            count += len(re.findall(pattern, content, re.IGNORECASE))
            
    elif extension == ".java":
        # Spring
        patterns = [
            r'@(GetMapping|PostMapping|PutMapping|DeleteMapping)',
        ]
        for pattern in patterns:
            count += len(re.findall(pattern, content))
            
    return count

def extract_imports(content: str, extension: str) -> list:
    """ Extract import statements from code """
    imports = []
    if extension == ".py":
        # Python imports
        patterns = [
            r'from\s+([\w\.]+)\s+import',
            r'import\s+([\w\.]+)',
        ]
        for pattern in patterns:
            imports.extend(re.findall(pattern, content))
            
    elif extension in [".js", ".ts", ".jsx", ".tsx"]:
        # JavaScript/TypeScript imports
        patterns = [
            r'from\s+["\']([^"\']+)["\']',
            r'require\(["\']([^"\']+)["\']\)',
        ]
        for pattern in patterns:
            imports.extend(re.findall(pattern, content))
    
    elif extension == ".java":
        # Java imports
        imports = re.findall(r'import\s+([\w\.]+);', content)
    
    elif extension == ".go":
        # Go imports
        imports = re.findall(r'import\s+"([^"]+)"', content)
    
    return imports
# --- Main Analysis Steps ---

async def preprocess_project(project: Project):
    """
    Extract and scan repository with progress tracking
    """
    # Get progress manager
    progress = get_progress_manager(project)
    
    await progress.milestone("Starting preprocessing phase")
    
    extract_path = f"storage/extracted/{project.id}"
    
    try:
        # Step 1: Extract archive
        await progress.info("Extracting project files...")
        
        if project.source_type == "zip":
            zip_path = f"storage/uploads/{project.id}.zip"
            
            if not os.path.exists(zip_path):
                raise Exception(f"Upload file not found: {zip_path}")
            
            os.makedirs(extract_path, exist_ok=True)
            
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                zip_ref.extractall(extract_path)
            
            await progress.processing("Project files extracted")
        
        elif project.source_type == "github":
            # GitHub clone logic here
            pass
        
        # Step 2: Scan files
        await progress.info("Scanning project structure...")
        
        all_files = []
        skip_patterns = [
            'node_modules', '.git', '__pycache__', '.venv', 
            'venv', 'dist', 'build', '.next', 'target'
        ]
        
        for root, dirs, files in os.walk(extract_path):
            # Skip excluded directories
            dirs[:] = [d for d in dirs if d not in skip_patterns]
            
            for file in files:
                file_path = os.path.join(root, file)
                relative_path = os.path.relpath(file_path, extract_path)
                all_files.append(relative_path)
        
        # Set total steps for progress tracking
        progress.set_total_steps(len(all_files))
        
        await progress.info(f"Found {len(all_files)} files to analyze")
        
        # Step 3: Process each file with progress
        file_count = 0
        endpoint_count = 0
        
        for relative_path in all_files:
            full_path = os.path.join(extract_path, relative_path)
            
            try:
                # Skip binary files
                if is_binary_file(full_path):
                    await progress.warning(
                        f"Skipped binary file: {os.path.basename(relative_path)}",
                        {"file": relative_path}
                    )
                    continue
                
                # Read file content
                with open(full_path, 'r', encoding='utf-8', errors='ignore') as f:
                    content = f.read()
                
                # Detect file characteristics
                extension = os.path.splitext(relative_path)[1]
                contains_api = detect_api_routes(content, extension)
                contains_db = detect_db_models(content, extension)
                contains_auth = detect_auth_code(content)
                is_config = is_config_file(relative_path)
                is_entry = is_entry_point(relative_path, content)
                
                # Count endpoints
                if contains_api:
                    endpoint_count += count_endpoints(content, extension)
                
                # Extract imports
                imports = extract_imports(content, extension)
                
                # Save to database
                await FileMetadata.create(
                    project=project,
                    file_path=relative_path,
                    file_name=os.path.basename(relative_path),
                    extension=extension,
                    size=os.path.getsize(full_path),
                    contains_api_routes=contains_api,
                    contains_db_models=contains_db,
                    contains_auth=contains_auth,
                    is_config_file=is_config,
                    is_entry_point=is_entry,
                    imports=imports
                )
                
                file_count += 1
                
                # Emit progress
                await progress.processing(
                    f"Analyzed: {os.path.basename(relative_path)}",
                    {"file": relative_path, "type": extension},
                    increment=True
                )
                
            except Exception as e:
                await progress.warning(
                    f"Error processing {os.path.basename(relative_path)}: {str(e)}",
                    {"file": relative_path, "error": str(e)}
                )
        
        # Update project metadata
        project.file_count = file_count
        project.endpoint_count = endpoint_count
        project.detected_framework = detect_framework_and_endpoints(content, extension)[0]
        project.detected_language = EXTENSION_TO_LANG.get(extension, "Unknown")
        await project.save()
        
        await progress.milestone(
            "Preprocessing complete",
            {
                "files_processed": file_count,
                "endpoints_found": endpoint_count
            }
        )
        
    except Exception as e:
        await progress.error(f"Preprocessing failed: {str(e)}")
        raise


def is_binary_file(filepath: str) -> bool:
    """Check if file is binary"""
    try:
        with open(filepath, 'rb') as f:
            chunk = f.read(1024)
            return b'\0' in chunk
    except:
        return True

async def chunk_code(project_id: str):
    project = await Project.get(id=project_id)
    files = await FileMetadata.filter(project=project).all()
    extract_path = f"storage/extracted/{project.id}"

    for file_meta in files:
        full_path = os.path.join(extract_path, file_meta.file_path)
        if not os.path.exists(full_path): continue

        with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
            code = f.read().replace("\x00", "")

        # Use LangChain's dynamic language splitter
        lang = EXTENSION_TO_LANG.get(file_meta.extension, Language.PYTHON)
        splitter = RecursiveCharacterTextSplitter.from_language(
            language=lang, chunk_size=1000, chunk_overlap=200
        )
        
        chunks = splitter.create_documents([code])

        for i, chunk in enumerate(chunks):
            await CodeChunk.create(
                project=project,
                file_metadata=file_meta,
                content=chunk.page_content,
                chunk_type=identify_chunk_type(chunk.page_content, file_meta.extension),
                start_line=i * 10, # Note: Line number tracking would require custom implementation
                end_line=(i + 1) * 10
            )




from tortoise.transactions import in_transaction

async def generate_embeddings_for_project(project_id: str):
    chunks = await CodeChunk.filter(project_id=project_id).all()
    if not chunks:
        return

    batch_size = 50

    for i in range(0, len(chunks), batch_size):
        batch = chunks[i : i + batch_size]
        texts = [c.content for c in batch]

        # 1. CALL OPENAI FIRST (No DB connection is being held idle here)
        try:
            response = await client.embeddings.create(
                input=texts,
                model="text-embedding-3-small"
            )
        except Exception as e:
            print(f"OpenAI Error: {e}")
            continue

        # 2. NOW OPEN THE DB CONNECTION AND UPDATE QUICKLY
        # Using 'in_transaction' ensures the connection is fresh and efficient
        async with in_transaction("default") as conn:
            for j, chunk in enumerate(batch):
                embedding_str = str(response.data[j].embedding)
                # Use the connection inside the transaction
                await conn.execute_query(
                    'UPDATE "codechunk" SET "embedding" = $1::vector WHERE "id" = $2',
                    [embedding_str, chunk.id]
                )
        
        print(f"✅ Updated batch {i//batch_size + 1}")



async def semantic_code_search(project_id: str, query: str, limit: int = 20):
    """
    Step 4: Search the codebase semantic layer.
    """
    res = await client.embeddings.create(
        input=[query],
        model="text-embedding-3-small"
    )
    query_vector_str = str(res.data[0].embedding)

    conn = Tortoise.get_connection("default")
    # Standard table names: codechunk and file_metadata
    sql = """
        SELECT 
            c.content, 
            c.chunk_type,
            f.file_path,
            (c.embedding <=> $1::vector) as distance
        FROM codechunk c
        JOIN filemetadata f ON c.file_metadata_id = f.id
        WHERE c.project_id = $2
        ORDER BY distance ASC
        LIMIT $3
    """
    return await conn.execute_query_dict(sql, [query_vector_str, project_id, limit])