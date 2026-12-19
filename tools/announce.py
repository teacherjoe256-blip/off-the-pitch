"""Post announce.txt to the channel and pin it. Writes the result to announce-result.txt."""
import os, requests, pathlib
root = pathlib.Path(__file__).resolve().parent.parent
token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
channel = os.environ.get("CHANNEL", "@offthepitchofficial")
api = f"https://api.telegram.org/bot{token}"
text = (root / "announce.txt").read_text(encoding="utf-8").strip()
out = []
r = requests.post(f"{api}/sendMessage", data={"chat_id": channel, "text": text,
                  "parse_mode": "HTML", "disable_web_page_preview": "true"}, timeout=60)
out.append(f"post: {r.status_code} {r.json().get('description', 'ok')}")
if r.ok:
    mid = r.json()["result"]["message_id"]
    out.append(f"message id: {mid}")
    p = requests.post(f"{api}/pinChatMessage", data={"chat_id": channel, "message_id": mid}, timeout=60)
    out.append(f"pin: {p.status_code} {p.json().get('description', 'ok')}")
(root / "announce-result.txt").write_text("\n".join(out) + "\n", encoding="utf-8")
print("\n".join(out))
