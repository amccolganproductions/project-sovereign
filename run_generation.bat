@echo off
cd backend
echo Running Population Engine...
.\uv.exe run db\population_engine.py
echo Running Exporter...
.\uv.exe run db\exporter.py
cd ..
echo Done.
