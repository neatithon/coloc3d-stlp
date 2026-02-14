# Coloc3D-STL

A tool for 3D microscopy colocalization analysis.

## Features
- 3D stack analysis
- Timelapse analysis
- Metrics calculation (Pearson, Manders)

## Getting Started

### Backend
1. Navigate to the `backend` directory.
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Run the server:
   ```bash
   uvicorn server:app --reload --host 0.0.0.0 --port 8000
   ```

### Frontend
1. Navigate to the `frontend` directory.
2. Install dependencies:
   ```bash
   npm install
   ```
3. Start the application:
   ```bash
   npm start
   ```
