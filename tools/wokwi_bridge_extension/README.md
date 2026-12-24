# Smart Storage Guardian — Optional Wokwi Chrome Bridge Extension (MV3)

Forwards live 3-zone JSON frames printed in the Wokwi ESP32 Serial Monitor directly to `http://127.0.0.1:8000/api/readings` (or a configured `cloudflared` URL) without needing Wokwi Private Gateway.

## Load Unpacked (Chrome / Edge)
1. Start the backend (`start_demo.bat` or `python present.py`).
2. Open `chrome://extensions` (or `edge://extensions`), enable **Developer mode**, click **Load unpacked**, and select `tools/wokwi_bridge_extension`.
3. Open the Wokwi circuit (`https://wokwi.com/projects/484260741858934785`), click **Play**, and keep the **Serial Monitor** visible.
4. Click the extension toolbar icon anytime to inspect forwarded frame counts, `HTTP 200` vs `422` status, or edit the target `/api/readings` URL.
