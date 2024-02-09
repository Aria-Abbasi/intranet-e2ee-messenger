import os

import uvicorn

from .app import create_app

if __name__ == "__main__":
    app = create_app(os.environ.get("DATABASE_PATH", "messenger.db"))
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))
