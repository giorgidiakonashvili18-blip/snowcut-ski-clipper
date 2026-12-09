# SnowCut — Ski Clipper

A small cloud-hostable ski-video clipping MVP. Upload a video, rank short windows by visual motion, export selected MP4 clips, and overlay your saved logo.

## Run locally
1. Install Python 3.11+ and FFmpeg.
2. `pip install -r requirements.txt`
3. `python app.py`
4. Open http://localhost:5000

## Deploy to Render
1. Create a GitHub repository and upload all project files.
2. In Render choose **New + → Blueprint**, then connect that repository.
3. Render reads `render.yaml` and creates the Docker web service plus persistent disk.
4. Open the deployed URL and upload your logo once, then upload ski videos.

The persistent disk keeps the logo between deploys/restarts. Uploaded videos and generated clips are temporary and may be cleared when the service restarts.

## Important limitations
This first version uses image-motion scoring, not a trained AI model. It tends to find visually active sections but does not truly recognize clean turns, jumps, crashes, gates, or aesthetically pleasing skiing. Review clips before publishing. For large videos, use a paid Render instance with enough RAM/CPU and disk. Do not upload footage you do not have permission to use.
