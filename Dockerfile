FROM python:3.13-slim

# Set working directory
WORKDIR /app

# Set environment variables
# Don't create .pyc files
ENV PYTHONDONTWRITEBYTECODE=1
# Don't buffer stdout/stderr
ENV PYTHONUNBUFFERED=1
ENV FLASK_APP=app.py
# Set production by default
ENV FLASK_ENV=production

# Every Python dependency ships a prebuilt wheel, so no compilers or -dev
# libraries are needed. curl is for the health check.
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# Install the exact versions from the lock file (see requirements.txt)
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.lock

# Copy project files
COPY . .

# Create volume for persistent data
VOLUME /app/data

# Expose port
EXPOSE 5000

# Health check
HEALTHCHECK --interval=30s --timeout=30s --start-period=5s --retries=3 \
  CMD curl -f http://localhost:5000/ || exit 1

# Run with uvicorn (FastAPI + Flask app) for production ASGI server
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "5000", "--workers", "1", "--backlog", "2048"]
