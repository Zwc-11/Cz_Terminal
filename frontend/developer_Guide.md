# Backend

cd Backtesting
# Activate your venv if you have one
uvicorn backend.py.src.bmxbt.api:app --host 0.0.0.0 --port 8000 --reload


# OR

# 1. Activate the virtual environment
.venv\Scripts\Activate

# 2. Install the backend package with dependencies
pip install -e backend/py[dev]

# 3. Now run the server
uvicorn bmxbt.api:app --host 0.0.0.0 --port 8000 --reload





# Frontend
cd frontend
npm run dev
