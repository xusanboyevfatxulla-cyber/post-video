FROM python:3.12-slim
RUN pip install --no-cache-dir imageio-ffmpeg==0.6.0 kurigram==2.2.28 TgCrypto-pyrofork
WORKDIR /app
COPY server.py .
CMD ["python", "server.py"]
