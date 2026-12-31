FROM python:3.10-slim

RUN apt-get update && apt-get install -y \
    openssl gcc default-libmysqlclient-dev pkg-config \
    libcairo2 libpango-1.0-0 libpangoft2-1.0-0 libpangocairo-1.0-0 \
    libgdk-pixbuf-2.0-0 libffi8 libjpeg62-turbo libopenjp2-7 \
    libxml2 libxslt1.1 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && openssl version

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY . /app

EXPOSE 5000

ENTRYPOINT ["python", "manage.py", "runserver"]
