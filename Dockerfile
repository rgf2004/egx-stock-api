# Use a lightweight Python image
FROM python:3.10-slim

# Set the directory where our code will live inside the container
WORKDIR /app

# Copy the requirements file first (better for caching)
COPY requirements.txt .

# Install dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Do not run as root: an unprivileged user with its own home (gunicorn keeps a
# control socket there) is enough, the app only reads its files.
RUN useradd --system --create-home --uid 10001 app
ENV PYTHONDONTWRITEBYTECODE=1

# Copy the entire 'app' directory contents into the container
# This copies app.py, templates/, and static/ all at once
COPY app/ .

USER app

# Expose the port Flask runs on
EXPOSE 5000

# Run under gunicorn instead of Flask's development server.
# The access log adds the client IP from CF-Connecting-IP (set by Cloudflare
# Tunnel) next to the proxy's own address.
# One worker keeps a single in-process price cache; threads handle concurrency.
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "8", "--access-logfile", "-", "--logger-class", "log_redaction.RedactingLogger", "--forwarded-allow-ips", "*", "--access-logformat", "%(h)s %({cf-connecting-ip}i)s %(l)s %(u)s %(t)s \"%(r)s\" %(s)s %(b)s \"%(f)s\" \"%(a)s\"", "app:app"]
