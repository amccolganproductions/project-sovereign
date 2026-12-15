@echo off
cd backend
echo Running On-Demand POI Layout Generator for %1...
.\uv.exe run db\generate_on_demand.py %1
echo Exporting Database...
.\uv.exe run db\exporter.py
cd ..
echo Done.
