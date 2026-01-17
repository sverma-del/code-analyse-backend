import os
import zipfile
import re
from openai import AsyncOpenAI
from tortoise import Tortoise
from models.projects import Project, FileMetadata, ProjectStatus, CodeChunk
from langchain_text_splitters import Language, RecursiveCharacterTextSplitter
from dotenv import load_dotenv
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

# --- Main Analysis Steps ---

async def preprocess_project(project: Project):
    extract_path = f"storage/extracted/{project.id}"
    os.makedirs(extract_path, exist_ok=True)

    if project.file_path and os.path.exists(project.file_path):
        with zipfile.ZipFile(project.file_path, 'r') as zip_ref:
            zip_ref.extractall(extract_path)

    total_endpoints = 0
    frameworks = []
    languages = []
    file_count = 0
    
    for root, dirs, files in os.walk(extract_path):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
        for file in files:
            # Check for config files to detect language
            if file in CONFIG_MAP:
                languages.append(CONFIG_MAP[file])

            ext = os.path.splitext(file)[1].lower()
            if ext not in EXTENSION_TO_LANG:
                continue
                
            file_count += 1
            full_path = os.path.join(root, file)
            rel_path = os.path.relpath(full_path, extract_path)

            with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read().replace("\x00", "")

            # Identify stack (existing code)
            fw, eps = detect_framework_and_endpoints(content, ext)
            if fw: frameworks.append(fw)
            total_endpoints += len(eps)
            
            # ✅ NEW: Extract rich metadata
            metadata = extract_metadata_by_extension(content, ext)

            # ✅ UPDATED: Store file with enhanced metadata
            await FileMetadata.create(
                project=project,
                file_path=rel_path,
                file_name=file,
                extension=ext,
                size=os.path.getsize(full_path),
                is_entry_point=(file in ENTRY_POINTS or rel_path in ENTRY_POINTS),
                imports=metadata["imports"],
                exports=metadata["exports"],
                contains_api_routes=metadata["contains_api_routes"],
                contains_db_models=metadata["contains_db_models"],
                contains_auth=metadata["contains_auth"],
                complexity_score=metadata["complexity_score"]
            )

    project.detected_framework = max(set(frameworks), default="Generic") if frameworks else "Unknown"
    project.detected_language = max(set(languages), default="Unknown") if languages else "Unknown"
    project.endpoint_count = total_endpoints
    project.file_count = file_count
    await project.save()

async def chunk_code(project_id: str):
    project = await Project.get(id=project_id)
    files = await FileMetadata.filter(project=project).all()
    extract_path = f"backend/storage/extracted/{project.id}"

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





async def generate_embeddings_for_project(project_id: str):
    """
    Step 3: Generate vectors for all chunks in batches.
    """
    chunks = await CodeChunk.filter(project_id=project_id).all()
    if not chunks:
        return

    batch_size = 50
    conn = Tortoise.get_connection("default")

    for i in range(0, len(chunks), batch_size):
        batch = chunks[i : i + batch_size]
        texts = [c.content for c in batch]

        response = await client.embeddings.create(
            input=texts,
            model="text-embedding-3-small"
        )

        for j, chunk in enumerate(batch):
            embedding_str = str(response.data[j].embedding)
            # Standard Tortoise table name for CodeChunk is "codechunk"
            await conn.execute_query(
                'UPDATE "codechunk" SET "embedding" = $1::vector WHERE "id" = $2',
                [embedding_str, chunk.id]
            )

async def semantic_code_search(project_id: str, query: str, limit: int = 5):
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