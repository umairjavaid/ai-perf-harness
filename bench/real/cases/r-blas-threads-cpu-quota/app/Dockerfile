FROM python:3.12-slim
RUN pip install --no-cache-dir numpy==2.1.3
WORKDIR /app
COPY rerank.py .
CMD ["python", "rerank.py"]
