FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY sinyal sinyal
COPY web web
ENV SINYAL_HOST=0.0.0.0 SINYAL_VAR=/app/var
EXPOSE 8000
CMD ["python", "-m", "sinyal"]
