# One Take Studio

**You make the song. The app makes it sound like a record.**
Upload (or record) your rap, a cappella or over a beat. The app cleans it up, mixes it, and masters it.
It never writes lyrics and never changes your voice. It only works on the *sound*.

## How to run it
1. Install Python 3.10+ and ffmpeg.
2. In this folder run: `pip install -r requirements.txt`
3. Start it: `python server.py`
4. Open http://localhost:8000 in your browser.

Command-line version (no website): `python engine.py myvocal.mp3 --beat beat.wav --style trap`

## What happens to your track (in order)
| Step | What it does |
|---|---|
| Measure | Listens first: how noisy the room is, how muddy or boxy the voice is, how far apart the loud and quiet words are |
| Noise removal | Takes out hiss, hum and fan noise, harder on noisier recordings |
| Rumble cut | Removes junk below 85 Hz (bumps, AC, traffic) |
| Trim | Cuts dead air at the start and end (a cappella only; with a beat, timing stays put) |
| Breath softening | Turns down the room between lines |
| Smart EQ | Cuts mud and boxiness only if it measured them; adds clarity and shine based on the style |
| Compression | Evens out loud and quiet words, set from your own levels |
| De-esser | Softens sharp S sounds |
| Reverb / echo | A little space, amount based on the style |
| Beat balance | Dips the beat where words live; sets the vocal just above the beat |
| Master | Glues it together, then makes it streaming-loud (-14 LUFS) or club-loud (-9) without distorting |

Every run comes with a "What we did & why" list.

## Files
- `engine.py`: the sound engine (all the audio work)
- `server.py`: the website's back end
- `static/index.html`: the page you see
- `jobs/`: uploads and results (not saved to git)
