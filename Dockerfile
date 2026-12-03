FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 TZ=America/Los_Angeles
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY syscheck ./syscheck
RUN useradd -m syscheck && mkdir -p /app/reports /app/data && chown syscheck /app/reports /app/data
USER syscheck
VOLUME /app/reports /app/data
EXPOSE 8080
CMD ["python", "-m", "syscheck", "serve", "--port", "8080"]
