import os
import zipfile
import io
import re
import requests
from fastapi import HTTPException, UploadFile
from models.projects import Project, SourceType
from models.users import User

UPLOAD_DIR = "storage/uploads"
MAX_FILE_SIZE = 100 * 1024 * 1024  # 100MB

# Extensions that count as "recognizable code"
CODE_EXTENSIONS = {
    '.py', '.js', '.ts', '.jsx', '.tsx', '.c', '.cpp', '.h', '.hpp', 
    '.java', '.go', '.rs', '.php', '.rb', '.pyw', '.html', '.css', '.sql'
}

os.makedirs(UPLOAD_DIR, exist_ok=True)

def is_code_file(filename: str) -> bool:
    return any(filename.endswith(ext) for ext in CODE_EXTENSIONS)

async def create_project_from_file(name: str, file: UploadFile, personas: list, user: User):
    # 1. Wrong file formats (Check extension)
    if not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Invalid format. Please upload a .zip file (RAR/7z not supported).")

    # 2. Files that are too large
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="File too large. Maximum size is 100MB.")

    # 3. Corrupted or incomplete ZIP files
    try:
        zip_buffer = io.BytesIO(content)
        if not zipfile.is_zipfile(zip_buffer):
            raise HTTPException(status_code=400, detail="The file is not a valid ZIP archive.")
        
        with zipfile.ZipFile(zip_buffer) as z:
            # Check for corruption
            if z.testzip() is not None:
                raise HTTPException(status_code=400, detail="ZIP file is corrupted.")
            
            # 4. Empty repositories or non-code repositories
            file_list = z.namelist()
            if not file_list:
                raise HTTPException(status_code=400, detail="The ZIP file is empty.")
            
            # Count code files
            code_files = [f for f in file_list if is_code_file(f)]
            if not code_files:
                raise HTTPException(
                    status_code=400, 
                    detail="No recognizable code found. System supports Python, JS, TS, Java, etc."
                )

    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="Malformed ZIP file.")

    # Save logic...
    project = await Project.create(
        name=name, user=user, source_type=SourceType.ZIP, personas=personas
    )
    file_path = os.path.join(UPLOAD_DIR, f"{project.id}.zip")
    with open(file_path, "wb") as f:
        f.write(content)
    
    project.file_path = file_path
    await project.save()
    return project

async def create_project_from_github(name: str, github_url: str, personas: list, user: User):
    # 5. Malformed GitHub URLs (Regex check)
    github_regex = r"^https://github\.com/[\w\-\.]+内/[\w\-\.]+(/)?$"
    if not re.match(r"^https://github\.com/[\w\-\.]+/.+", github_url):
        raise HTTPException(status_code=400, detail="Invalid GitHub URL format.")

    # 6. Private repositories or non-existent repos
    try:
        # We perform a HEAD request to check visibility without downloading everything
        response = requests.head(github_url, timeout=5)
        if response.status_code == 404:
            raise HTTPException(status_code=404, detail="GitHub repository not found or is private.")
        if response.status_code != 200:
            raise HTTPException(status_code=400, detail="Could not access GitHub repository.")
    except requests.RequestException:
        raise HTTPException(status_code=400, detail="Failed to connect to GitHub.")

    project = await Project.create(
        name=name, user=user, source_type=SourceType.GITHUB, github_url=github_url, personas=personas
    )
    return project