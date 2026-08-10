FROM python:3.12-slim

WORKDIR /srv/app

# Biblioteki systemowe dla weasyprint (Etap C: HTML/CSS -> PDF materialu).
# Osobna warstwa PRZED COPY requirements.txt - nie uniewazniana zmianami w
# zaleznosciach pip.
RUN apt-get update && apt-get install -y --no-install-recommends \
      libpango-1.0-0 libpangocairo-1.0-0 libgdk-pixbuf-2.0-0 \
      libffi-dev shared-mime-info fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
