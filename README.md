Folder structure


/hue-agent-system
├── .env                        # Global environment variables
├── pyproject.toml              # Managed by uv
├── docker-compose.yml          # For PostgreSQL + pgvector
├── backend/
│   ├── main.py                 # FastAPI entry point
│   ├── aerich.ini              # Aerich configuration file
│   ├── api/                    # Route handlers
│   │   ├── auth.py             # Signup, Login, Role logic
│   │   └── projects.py         # Project creation & upload logic
│   ├── core/                   # Configuration & Security
│   │   ├── config.py           # Pydantic Settings
│   │   ├── security.py         # JWT and Hashing utilities
│   │   └── db.py               # Tortoise-ORM init & connection logic
│   ├── models/                 # Tortoise-ORM models
│   │   ├── users.py            
│   │   └── projects.py         
│   ├── schemas/                # Pydantic models (Request/Response)
│   │   ├── user_schema.py
│   │   └── project_schema.py
│   ├── services/               # Business logic (The "Heavy Lifting")
│   │   ├── file_service.py     # ZIP validation and storage
│   │   └── github_service.py   # GitHub URL validation/cloning
│   ├── storage/                # Local directory for uploaded ZIPs
│   │   └── .gitkeep
│   └── migrations/             # Aerich migration files (Auto-generated)
├── frontend/
│   └── app.py                  # Streamlit entry point
└── .python-version             # Created by uv



Start Command.

uv run uvicorn main:app --reload


Since Tortoise-ORM doesn't have a native "Vector" field, we will add the vector column using a raw SQL migration and query it using raw SQL.
