# LiteChat v1.0

Small LAN chat server for Raspberry Pi, with a browser client and terminal client.

## Install on Raspberry Pi OS

```bash
sudo apt update
sudo apt install -y python3 python3-venv
mkdir -p ~/LiteChat
cd ~/LiteChat
# Copy/extract the project files here
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```