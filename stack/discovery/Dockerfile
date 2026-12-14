# Tiny discovery service. python-zeroconf is the mDNS library Home Assistant
# itself uses; nothing else is installed.
FROM python:3.13-alpine
RUN pip install --no-cache-dir zeroconf==0.154.1
COPY discovery.py /app/discovery.py
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "/app/discovery.py"]
