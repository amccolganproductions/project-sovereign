@echo off
call "C:\Program Files\Microsoft Visual Studio\18\Enterprise\VC\Auxiliary\Build\vcvarsall.bat" amd64
"C:\Users\dmcco\AppData\Local\Programs\Python\Python314\python.exe" -m pip install -r requirements.txt
