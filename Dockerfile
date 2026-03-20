# Dockerfile — Pipeline image
# Build:  docker build -t pipeline .
# Run:    docker compose up

FROM python:3.11-slim

# Set working directory
WORKDIR /app

# Install dependencies first (cached layer — only rebuilds if requirements change)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the project
COPY . .

# Create directories that the pipeline writes to at runtime
RUN mkdir -p logs data

# Default command — can be overridden in docker-compose.yml
CMD ["python", "main.py", "run"]
