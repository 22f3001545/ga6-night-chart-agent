# Obtain the private GA6 chart link

1. Open the GA6 page in your own authenticated browser.
2. Find the **Open your chart** link in Question 2 and copy its URL. If absent, inspect the existing links in DevTools for a `/questionData` href containing `questionId=q-night-chart-server`.
3. Keep the signed URL private. Never commit, screenshot, paste in chat, or expose its `quizSign` parameter.
4. Enter it only when `configure.py` prompts in your Azure VM terminal.
5. Run `.venv/bin/python preflight.py` and confirm authentication is working before starting the service.

Do not execute random scripts in the exam site's browser console or transmit its signed link to an external service.
