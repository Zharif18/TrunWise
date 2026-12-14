# Launch TurnWise 3D Ward Digital Twin Prototype
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Start-Process python -ArgumentList "$root\backend\witness.py" -WindowStyle Minimized
Start-Sleep -Seconds 1
Start-Process python -ArgumentList "$root\backend\server.py" -WindowStyle Minimized
Start-Sleep -Seconds 1
Start-Process python -ArgumentList "$root\backend\sim_beds.py" -WindowStyle Minimized
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root\frontend'; npm run dev"
Start-Sleep -Seconds 3
Start-Process "http://localhost:5173"
