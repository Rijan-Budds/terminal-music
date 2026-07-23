#!/bin/bash

# Exit immediately if a command exits with a non-zero status
set -e

echo "================================================="
echo "💿 Starting Jukebox Player Environment Setup 💿"
echo "================================================="

# 1. Update package lists
echo "🔄 Updating package lists..."
sudo apt update -y

# 2. Install System Dependencies (mpv, cava, python3-pip)
echo "📦 Installing system dependencies (mpv, cava, pip)..."
sudo apt install -y mpv python3-pip python3-venv

# Check if CAVA is available in the default repository, otherwise print a note
if ! command -v cava &> /dev/null; then
    echo "⚠️  cava could not be installed automatically via apt."
    echo "   Attempting to add the community PPA or build instructions..."
    # Ubuntu universe usually contains cava, but if it fails:
    sudo apt install -y ALSA-utils libfftw3-dev libasound2-dev libiniparser-dev libsdl2-dev
    echo "   Please install CAVA manually or ensure the universe repo is enabled."
fi

# 3. Create a Python Virtual Environment (Best practice for modern Ubuntu)
echo "🐍 Setting up Python Virtual Environment..."
if [ ! -d ".venv" ]; then
    python3 -m venv .venv
fi

# Activate the virtual environment
source .venv/bin/activate

# 4. Install Python Dependencies
echo "📥 Installing required Python modules..."
pip install --upgrade pip
if [ -f "requirements.txt" ]; then
    pip install -r requirements.txt
else
    pip install ytmusicapi readchar requests
fi

echo "================================================="
echo "✅ Setup Complete!"
echo "🚀 To run your player, use the following commands:"
echo "   source .venv/bin/activate"
echo "   python3 your_script_name.py"
echo "================================================="

#!/bin/bash
echo "Installing System Dependencies..."
sudo apt update && sudo apt install -y mpv cava chafa yt-dlp
pip install -r requirements.txt
echo "Done! Run python player.py to start."