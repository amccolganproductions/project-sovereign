@echo off
rem The Fit Studio: tune how clothes sit on the mannequin people, on the real fit pipeline.
rem Leave this window open while you work; close it to stop.
title Fit Studio
cd /d "%~dp0"
node "spikes\mannequin\fitstudio\serve.mjs" %*
if errorlevel 1 pause
