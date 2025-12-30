# Backend

cd E:\Cz_Terminal
# Activate your venv if you have one
python -m uvicorn bmxbt.api:app --host 0.0.0.0 --port 8000 --app-dir E:\Cz_Terminal\backend\py\src

# Frontend
cd E:\Cz_Terminal\frontend
npm run dev
