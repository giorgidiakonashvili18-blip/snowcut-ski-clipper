FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libglib2.0-0 libgl1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV PORT=10000
ENV DATA_DIR=/var/data/ski-clipper
ENV LOGO_PATH=/var/data/logo.png
CMD ["sh", "-c", "gunicorn --bind 0.0.0.0:${PORT} --timeout 900 --workers 1 --worker-class gthread --threads 4 app:app"]
