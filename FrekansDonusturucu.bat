@echo off
rem Frekans Donusturucu baslaticisi
where pyw >nul 2>nul
if errorlevel 1 (
  echo Python bulunamadi. python.org adresinden Python kurun.
  pause
  exit /b 1
)
start "" pyw "%~dp0FrekansDonusturucu.pyw"
