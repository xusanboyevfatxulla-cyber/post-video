FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends fonts-inter fonts-dejavu-core tesseract-ocr && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir imageio-ffmpeg==0.6.0 kurigram==2.2.28 TgCrypto-pyrofork Pillow
WORKDIR /app
COPY server.py .
CMD ["python", "server.py"]
