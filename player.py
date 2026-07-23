import sys
import os
import subprocess
import time
import tempfile
import json
import socket
import atexit
from ytmusicapi import YTMusic
import readchar
import threading
import requests
import re
import shutil

# Global variables
IPC_SOCKET = "/tmp/mpv-socket"
config_path = ""
yt = YTMusic()

# Queue & State Management
music_queue = []       
current_track = None   
last_played_track = None 
loop_mode = False      
stop_visualizer = False
mpv_proc = None

# Dashboard UI States
current_status = "💿 Ready"
show_help_overlay = False
show_queue_overlay = False
show_lyrics_overlay = False

# Synced Lyrics & Art Context
parsed_lyrics = []       
current_playback_time = 0.0
total_duration = 0.0
ascii_art_lines = []
lyrics_lock = threading.Lock()
art_lock = threading.Lock()

def clean_terminal():
    os.system('clear' if os.name == 'posix' else 'cls')

def format_time(seconds):
    if not seconds or seconds < 0:
        return "00:00"
    m, s = divmod(int(seconds), 60)
    return f"{m:02d}:{s:02d}"

def render_timeline_bar(curr, total, width=20):
    if not total or total <= 0:
        return f"▶ {format_time(curr)} [--------------------] --:--"
    
    pct = min(curr / total, 1.0)
    filled = int(width * pct)
    bar = "█" * filled + "░" * (width - filled)
    return f"▶ {format_time(curr)} [{bar}] {format_time(total)}"

def fetch_ascii_art(track):
    """Downloads thumbnail and converts it to ASCII art lines using chafa if available."""
    global ascii_art_lines
    
    chafa_path = shutil.which("chafa")
    if not chafa_path:
        with art_lock:
            ascii_art_lines = [
                " ┌────────────────────┐ ",
                " │  Install 'chafa'   │ ",
                " │  for Album Art!    │ ",
                " │                    │ ",
                " │  sudo apt install  │ ",
                " │        chafa       │ ",
                " └────────────────────┘ "
            ]
        return

    with art_lock:
        ascii_art_lines = [" [Loading Art...] "]
        
    if not track or not track.get('videoId'):
        with art_lock:
            ascii_art_lines = []
        return

    # High-res YouTube thumbnail URL
    thumb_url = f"https://img.youtube.com/vi/{track['videoId']}/hqdefault.jpg"
    
    try:
        res = requests.get(thumb_url, timeout=4)
        if res.status_code == 200:
            with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp_img:
                tmp_img.write(res.content)
                tmp_path = tmp_img.name

            # Run chafa to generate terminal artwork (Width: 26, Height: 12)
            cmd = [chafa_path, "--size=26x12", tmp_path]
            output = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, text=True)
            
            lines = output.splitlines()
            with art_lock:
                ascii_art_lines = lines
                
            os.remove(tmp_path)
            return
    except Exception:
        pass

    with art_lock:
        ascii_art_lines = [
            " ┌────────────────────┐ ",
            " │                    │ ",
            " │   NO ALBUM ART     │ ",
            " │     AVAILABLE      │ ",
            " │                    │ ",
            " └────────────────────┘ "
        ]

def draw_dashboard():
    """Redraws the interface with ASCII Art side-by-side."""
    global current_playback_time, total_duration, parsed_lyrics, ascii_art_lines
    clean_terminal()
    print("=========================================================")
    print("               💿 TERMINAL JUKEBOX ACTIVE                ")
    print("=========================================================")

    # Prepare info side
    title = current_track.get('title', 'None') if current_track else 'None'
    timeline_str = render_timeline_bar(current_playback_time, total_duration)
    
    info_lines = [
        f"🔊 Title:  {title[:30]}",
        f"⏱️  Time:   {timeline_str}",
        f"📢 Status: {current_status}",
        "-----------------------------------------",
        "🎧 DJ Controls: [h] Help  | [s] Search",
        "                [v] Queue | [y] Lyrics",
        "                [d] Down. | [q] Main Menu"
    ]

    # Combine ASCII art and metadata side-by-side
    with art_lock:
        art = list(ascii_art_lines)

    max_rows = max(len(art), len(info_lines))
    for i in range(max_rows):
        left = art[i] if i < len(art) else " " * 26
        right = info_lines[i] if i < len(info_lines) else ""
        print(f"{left}  │  {right}")

    print("---------------------------------------------------------")

    if show_help_overlay:
        print("\n📖 --- DJ PLAYER HELP DESK ---")
        print("  [Space]   -> Play / Pause Toggle")
        print("  [r]       -> Toggle Audio Direction (Reverse Play)")
        print("  [← / →]   -> Rewind / Fast Forward 10 Seconds")
        print("  [+ / -]   -> Volume Up / Volume Down")
        print("  [[ / ]]   -> Decrease / Increase Playback Tempo Speed")
        print("  [0]       -> Reset Tempo Speed back to 1.0x")
        print("  [l]       -> Toggle Track Loop Mode")
        print("  [s]       -> Search & Add tracks to Active Queue")
        print("  [v]       -> View Current Queue List")
        print("  [y]       -> Toggle/View Synced Lyrics")
        print("  [d]       -> Download Current Track as MP3")
        print("  [n]       -> Skip to Next Track")
        print("  [h]       -> Toggle/Close Help Desk Menu")
        print("  [q]       -> Stop current song & go back to main menu")
        print("  [x]       -> Exit application")
        print("---------------------------------------------------------")

    if show_queue_overlay:
        print("\n📋 --- CURRENT PLAYBACK QUEUE ---")
        if not music_queue:
            print("  (Queue is currently empty - YouTube Autoplay is standby)")
        else:
            for idx, t in enumerate(music_queue):
                print(f"  [{idx + 1}] {t.get('title')}")
        print("---------------------------------------------------------")

    if show_lyrics_overlay:
        print("\n🎤 --- LIVE SYNCED LYRICS ---")
        with lyrics_lock:
            if not parsed_lyrics:
                print("   Searching or no timed lyrics found for this song...")
            else:
                active_idx = -1
                for i, line in enumerate(parsed_lyrics):
                    if current_playback_time >= line['time']:
                        active_idx = i
                    else:
                        break

                lines_before = 3  
                lines_after = 8  

                start_idx = max(0, active_idx - lines_before)
                end_idx = min(len(parsed_lyrics), active_idx + lines_after + 1)

                if active_idx < lines_before:
                    end_idx = min(len(parsed_lyrics), start_idx + lines_before + lines_after + 1)

                for i in range(start_idx, end_idx):
                    line = parsed_lyrics[i]
                    if i == active_idx:
                        print(f"\033[1;37m👉 {line['text']}\033[0m")
                    else:
                        print(f"\033[2;90m   {line['text']}\033[0m")
                        
        print("---------------------------------------------------------")
        
    print("\n") 

def update_status(msg):
    global current_status
    current_status = msg
    draw_dashboard()

def parse_time(time_str):
    try:
        parts = time_str.split(':')
        minutes = int(parts[0])
        seconds = float(parts[1])
        return minutes * 60 + seconds
    except ValueError:
        return 0.0

def fetch_synced_lyrics(title, artist):
    global parsed_lyrics
    with lyrics_lock:
        parsed_lyrics = []
        
    try:
        url = "https://lrclib.net/api/get"
        params = {'track_name': title, 'artist_name': artist}
        response = requests.get(url, params=params, timeout=5)
        
        if response.status_code == 200:
            data = response.json()
            synced_text = data.get('syncedLyrics')
            
            if synced_text:
                lines = synced_text.split('\n')
                temp_lyrics = []
                for line in lines:
                    match = re.match(r'^\[(\d+:\d+\.?\d*)\](.*)', line.strip())
                    if match:
                        t_val = parse_time(match.group(1))
                        text = match.group(2).strip()
                        temp_lyrics.append({'time': t_val, 'text': text})
                
                with lyrics_lock:
                    parsed_lyrics = temp_lyrics
                return
                
            plain_text = data.get('plainLyrics')
            if plain_text:
                temp_lyrics = [{'time': 0.0, 'text': "[Plain Text Lyrics Context Only]"}]
                for line in plain_text.split('\n'):
                    if line.strip():
                        temp_lyrics.append({'time': 0.0, 'text': line.strip()})
                with lyrics_lock:
                    parsed_lyrics = temp_lyrics
                return

    except Exception:
        pass
        
    with lyrics_lock:
        parsed_lyrics = [{'time': 0.0, 'text': "❌ No synchronized lyrics available for this song."}]

def download_current_track(track):
    if not track or not track.get('videoId'):
        return
        
    video_id = track['videoId']
    title = track.get('title', 'Unknown Track')
    url = f"https://www.youtube.com/watch?v={video_id}"
    
    # Save directly to ~/your music (Creates folder if missing)
    download_dir = os.path.expanduser("~/your music")
    os.makedirs(download_dir, exist_ok=True)
    
    output_template = os.path.join(download_dir, "%(title)s.%(ext)s")
    
    cmd = [
        "yt-dlp",
        "-x",
        "--audio-format", "mp3",
        "--audio-quality", "0",
        "--newline",
        "-o", output_template,
        url
    ]
    
    update_status(f"📥 Starting download for '{title}'...")
    
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in iter(proc.stdout.readline, ''):
            if '[download]' in line and '%' in line:
                pct_match = re.search(r'(\d+\.\d+)%', line)
                speed_match = re.search(r'at\s+([^\s]+)', line)
                
                if pct_match:
                    pct = pct_match.group(1)
                    speed = speed_match.group(1) if speed_match else ""
                    update_status(f"📥 Downloading: {pct}% ({speed})")
            elif '[ExtractAudio]' in line:
                update_status("⚙️ Converting audio stream to MP3...")
                
        proc.wait()
        if proc.returncode == 0:
            update_status("✅ Saved MP3 to ~/your music!")
        else:
            update_status(f"❌ Failed to download '{title}'.")
    except Exception:
        update_status("❌ Error during download.")

def track_mpv_time_and_refresh():
    global current_playback_time, total_duration, stop_visualizer
    while not stop_visualizer:
        if mpv_proc and mpv_proc.poll() is None:
            try:
                payload_time = json.dumps({"command": ["get_property", "time-pos"]}) + "\n"
                payload_dur = json.dumps({"command": ["get_property", "duration"]}) + "\n"
                
                client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                client.connect(IPC_SOCKET)
                
                client.sendall(payload_time.encode('utf-8'))
                res_time = client.recv(1024).decode('utf-8')
                
                client.sendall(payload_dur.encode('utf-8'))
                res_dur = client.recv(1024).decode('utf-8')
                
                client.close()
                
                data_time = json.loads(res_time)
                data_dur = json.loads(res_dur)
                
                if "data" in data_time and data_time["data"] is not None:
                    current_playback_time = float(data_time["data"])
                if "data" in data_dur and data_dur["data"] is not None:
                    total_duration = float(data_dur["data"])
                    
                draw_dashboard()
            except Exception:
                pass
        time.sleep(0.4)

def search_and_add_to_queue(yt_instance, interactive=True):
    if not interactive:
        query = input("\n🎵 Enter song or artist name to start: ").strip()
    else:
        clean_terminal()
        print("="*40)
        query = input("🔍 [Queue Search] Enter song/artist name: ").strip()
        print("="*40)

    if not query:
        print("Search cannot be empty.")
        time.sleep(1)
        return False

    print("🔎 Searching YouTube Music...")
    try:
        results = yt_instance.search(query, filter="songs")[:5]
    except Exception as e:
        print(f"Search failed: {e}")
        time.sleep(1.5)
        return False

    if not results:
        print("No results found.")
        time.sleep(1.5)
        return False

    print("\n--- Search Results ---")
    for idx, track in enumerate(results):
        title = track.get('title', 'Unknown Title')
        artists = ", ".join([a['name'] for a in track.get('artists', [])])
        print(f"[{idx + 1}] {title} - {artists}")

    while True:
        choice = input("\nSelect a number to add to queue (or 'c' to cancel, 'x' to exit): ").strip().lower()
        if choice == 'c':
            return False
        if choice == 'x':
            print("\nGoodbye!")
            sys.exit(0)
        if choice.isdigit() and 1 <= int(choice) <= len(results):
            selected = results[int(choice) - 1]
            music_queue.append(selected)
            print(f"✅ Added to Queue: {selected.get('title')}")
            time.sleep(1)
            return True
        print("Invalid selection. Try again.")

def fetch_autoplay_next(video_id):
    try:
        playlist = yt.get_watch_playlist(videoId=video_id, limit=5)
        tracks = playlist.get('tracks', [])
        for candidate in tracks:
            if candidate.get('videoId') != video_id:
                return candidate
    except Exception:
        pass
    return None

def get_audio_stream(video_id):
    url = f"https://www.youtube.com/watch?v={video_id}"
    cmd = ["yt-dlp", "-g", "-f", "ba", url]
    try:
        stream_url = subprocess.check_output(cmd, stderr=subprocess.DEVNULL).decode("utf-8").strip()
        return stream_url
    except Exception:
        return None

def send_mpv_command(command_list):
    try:
        payload = json.dumps({"command": command_list}) + "\n"
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(IPC_SOCKET)
        client.sendall(payload.encode('utf-8'))
        client.close()
    except Exception:
        pass

def run_visualizer():
    global stop_visualizer, config_path
    if not os.path.exists(config_path):
        return
    cava_cmd = ["cava", "-p", config_path]
    proc = subprocess.Popen(cava_cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    bars_chars = [" ", " ", "▂", "▃", "▄", "▅", "▆", "▇", "█"]
    
    try:
        while not stop_visualizer:
            line = proc.stdout.readline()
            if not line:
                break
            values = line.strip().split(';')
            output_str = ""
            for v in values:
                if v.isdigit():
                    val = min(max(int(v), 0), 8)
                    output_str += bars_chars[val] + " "
            if output_str.strip() and not show_lyrics_overlay:
                sys.stdout.write(f"\r📊 Visualizer:  {output_str}        ")
                sys.stdout.flush()
    finally:
        proc.terminate()
        proc.wait()

def control_loop():
    global stop_visualizer, loop_mode, current_track, mpv_proc
    global show_help_overlay, show_queue_overlay, show_lyrics_overlay
    
    draw_dashboard()
    stop_visualizer = False
    
    viz_thread = threading.Thread(target=run_visualizer)
    viz_thread.daemon = True
    viz_thread.start()
    
    timer_thread = threading.Thread(target=track_mpv_time_and_refresh)
    timer_thread.daemon = True
    timer_thread.start()
    
    is_paused = False
    is_reversed = False
    current_speed = 1.0
    
    while True:
        if mpv_proc and mpv_proc.poll() is not None:
            stop_visualizer = True
            viz_thread.join()
            timer_thread.join()
            return "finished"

        key = readchar.readkey()
        
        if key.lower() == 'h':
            show_help_overlay = not show_help_overlay
            show_queue_overlay = False
            show_lyrics_overlay = False
            draw_dashboard()
        elif key.lower() == 'v':
            show_queue_overlay = not show_queue_overlay
            show_help_overlay = False
            show_lyrics_overlay = False
            draw_dashboard()
        elif key.lower() == 'y':
            show_lyrics_overlay = not show_lyrics_overlay
            show_help_overlay = False
            show_queue_overlay = False
            draw_dashboard()
        elif key.lower() == 'd':
            if current_track:
                dl_thread = threading.Thread(target=download_current_track, args=(current_track,))
                dl_thread.daemon = True
                dl_thread.start()
            else:
                update_status("⚠️ No track playing to download.")
        elif key.lower() == 's':
            stop_visualizer = True
            viz_thread.join()
            timer_thread.join()
            search_and_add_to_queue(yt, interactive=True)
            
            stop_visualizer = False
            viz_thread = threading.Thread(target=run_visualizer)
            viz_thread.daemon = True
            viz_thread.start()
            timer_thread = threading.Thread(target=track_mpv_time_and_refresh)
            timer_thread.daemon = True
            timer_thread.start()
            draw_dashboard()
        elif key == ' ':
            if not is_paused:
                send_mpv_command(["set_property", "pause", True])
                is_paused = True
                update_status("⏸️  Paused")
            else:
                send_mpv_command(["set_property", "pause", False])
                is_paused = False
                update_status("▶️ Playing forward")
        elif key.lower() == 'r':
            is_reversed = not is_reversed
            if is_reversed:
                send_mpv_command(["af", "set", "areverse"])
                send_mpv_command(["seek", 0, "relative"])
                update_status("🔄 REVERSE MODE ACTIVE")
            else:
                send_mpv_command(["af", "set", ""])
                send_mpv_command(["seek", 0, "relative"])
                update_status("▶️ Playing forward")
        elif key == '+':
            send_mpv_command(["add", "volume", 5])
            update_status("🔊 Volume increased (+5)")
        elif key == '-':
            send_mpv_command(["add", "volume", -5])
            update_status("🔉 Volume decreased (-5)")
        elif key == ']':
            current_speed = min(current_speed + 0.1, 3.0)
            send_mpv_command(["set_property", "speed", current_speed])
            update_status(f"⚡ Speed: {current_speed:.1f}x")
        elif key == '[':
            current_speed = max(current_speed - 0.1, 0.3)
            send_mpv_command(["set_property", "speed", current_speed])
            update_status(f"⚡ Speed: {current_speed:.1f}x")
        elif key == '0':
            current_speed = 1.0
            send_mpv_command(["set_property", "speed", 1.0])
            update_status("⚡ Speed Reset to 1.0x")
        elif key.lower() == 'l':
            loop_mode = not loop_mode
            status = "ENABLED" if loop_mode else "DISABLED"
            update_status(f"🔁 Loop Mode: {status}")
        elif key.lower() == 'n':
            stop_visualizer = True
            send_mpv_command(["quit"])
            viz_thread.join()
            timer_thread.join()
            return "next"
        elif key.lower() == 'q':
            stop_visualizer = True
            send_mpv_command(["quit"])
            viz_thread.join()
            timer_thread.join()
            return "menu"
        elif key.lower() == 'x':
            send_mpv_command(["quit"])
            print("\nGoodbye!")
            sys.exit(0)
        elif key == readchar.key.RIGHT:
            send_mpv_command(["seek", 10, "relative"])
            update_status("⏩ Fast Forward 10s")
        elif key == readchar.key.LEFT:
            send_mpv_command(["seek", -10, "relative"])
            update_status("⏪ Rewind 10s")

def handle_countdown():
    if not music_queue:
        return True
        
    next_up = music_queue[0]
    clean_terminal()
    print("=================================")
    print("      ⏳ TRACK TRANSITION        ")
    print("=================================")
    print(f"⏳ Next Up: {next_up.get('title')}")
    print("👉 Press [Enter] to play instantly | [c] to cancel track & return to menu")
    print("---------------------------------------------------------")
    
    for remaining in range(10, 0, -1):
        sys.stdout.write(f"\r⏱️ Auto-starting in {remaining} seconds... ")
        sys.stdout.flush()
        
        import select
        ready, _, _ = select.select([sys.stdin], [], [], 1.0)
        if ready:
            response = sys.stdin.readline().strip().lower()
            if response == 'c':
                music_queue.pop(0)
                return False
            else:
                return True
    return True

def main():
    global config_path, mpv_proc, current_track, loop_mode, last_played_track
    global current_status, show_help_overlay, show_queue_overlay, show_lyrics_overlay, music_queue
    global current_playback_time, total_duration
    
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
        f.write("[general]\nbars = 12\n\n[output]\nmethod = raw\ndata_format = ascii\nstyle = basic\nascii_max_range = 8\n")
        config_path = f.name

    def cleanup_on_exit():
        global stop_visualizer
        stop_visualizer = True
        if mpv_proc and mpv_proc.poll() is None:
            mpv_proc.terminate()
            mpv_proc.wait()
        if os.path.exists(config_path):
            os.remove(config_path)
        if os.path.exists(IPC_SOCKET):
            os.remove(IPC_SOCKET)

    atexit.register(cleanup_on_exit)

    try:
        while True:
            if not music_queue and not current_track:
                if last_played_track and last_played_track.get('videoId'):
                    current_status = "✨ Fetching YouTube Autoplay recommendations..."
                    clean_terminal()
                    autoplay_track = fetch_autoplay_next(last_played_track['videoId'])
                    if autoplay_track:
                        music_queue.append(autoplay_track)
                        current_status = f"✨ YouTube Autoplay queued: {autoplay_track.get('title')}"
                    else:
                        last_played_track = None
                
                if not music_queue:
                    clean_terminal()
                    print("=================================")
                    print("   Terminal Player Jukebox v9    ")
                    print("=================================")
                    search_and_add_to_queue(yt, interactive=False)
                    continue
            
            if not current_track and music_queue:
                current_track = music_queue.pop(0)
                last_played_track = current_track
                current_status = "CD Loading audio track stream..."
                show_help_overlay = False
                show_queue_overlay = False
                show_lyrics_overlay = False
                current_playback_time = 0.0
                total_duration = 0.0
                
            if not current_track:
                continue
            
            title = current_track.get('title', '')
            artist = ""
            if current_track.get('artists'):
                artist = current_track['artists'][0].get('name', '')
            
            # Fetch lyrics in background
            lyrics_thread = threading.Thread(target=fetch_synced_lyrics, args=(title, artist))
            lyrics_thread.daemon = True
            lyrics_thread.start()

            # Fetch ASCII artwork in background
            art_thread = threading.Thread(target=fetch_ascii_art, args=(current_track,))
            art_thread.daemon = True
            art_thread.start()

            stream_url = get_audio_stream(current_track['videoId'])
            if not stream_url:
                current_track = None
                time.sleep(1)
                continue

            if os.path.exists(IPC_SOCKET):
                os.remove(IPC_SOCKET)
                
            mpv_cmd = [
                "mpv", 
                "--no-video", 
                f"--input-ipc-server={IPC_SOCKET}", 
                "--cache=yes",
                "--demuxer-max-bytes=500MiB",
                "--demuxer-seekable-cache=yes",
                stream_url
            ]
            mpv_proc = subprocess.Popen(mpv_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            
            time.sleep(1.2)
            current_status = "▶️ Playing forward"
            
            action = control_loop()
            
            if action == "menu":
                current_track = None
                last_played_track = None  
                music_queue.clear()       
                continue
            
            if action == "finished" or action == "next":
                if loop_mode:
                    pass
                else:
                    current_track = None
                    if not music_queue and last_played_track:
                        autoplay_track = fetch_autoplay_next(last_played_track['videoId'])
                        if autoplay_track:
                            music_queue.append(autoplay_track)
                    
                    if music_queue:
                        should_play = handle_countdown()
                        if not should_play:
                            current_track = None
            
    except KeyboardInterrupt:
        print("\n\nExiting safely...")
        sys.exit(0)

if __name__ == "__main__":
    main()