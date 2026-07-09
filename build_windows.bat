@echo off
REM GARI Windows packaging — produces dist\GARI\GARI.exe
REM Run from the gari folder. Requires: pip install pyinstaller
pip install pyinstaller
pyinstaller --noconfirm --name GARI --windowed ^
  --add-data "ui/dist;ui/dist" ^
  --collect-all tree_sitter --collect-all tree_sitter_typescript ^
  --hidden-import engine.walker --hidden-import engine.parser ^
  --hidden-import engine.resolver --hidden-import engine.graph ^
  --hidden-import engine.store --hidden-import engine.router ^
  --hidden-import engine.retrieval --hidden-import engine.composer ^
  --hidden-import engine.llm --hidden-import engine.embeddings ^
  --hidden-import uvicorn.logging --hidden-import uvicorn.protocols.http.auto ^
  --hidden-import uvicorn.protocols.websockets.auto --hidden-import uvicorn.lifespan.on ^
  shell\main.py
echo.
echo Done. Your app is in dist\GARI\GARI.exe
echo Note: FAISS semantic search is not bundled (too heavy) - it works
echo automatically if the user has the pip packages installed.
