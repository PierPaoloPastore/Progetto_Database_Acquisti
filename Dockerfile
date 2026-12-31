FROM python:3.10-slim-trixie AS cms
WORKDIR /opt/invoice-cms
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-21-jdk-headless \
    && rm -rf /var/lib/apt/lists/*
RUN set -eu; for lib in bcpkix bcprov bcutil; do \
    python -c "import urllib.request; urllib.request.urlretrieve('https://repo.maven.apache.org/maven2/org/bouncycastle/$lib-jdk18on/1.83/$lib-jdk18on-1.83.jar', '$lib.jar')"; \
    done; printf '%s\n' \
    'd3c4c6b700c74ef8164bb15e549d939721b8f14fc0ff89fe19b220243bcfcbd8  bcpkix.jar' \
    '82cf3a2af766c3bc874f6d36b9f20a8b99a8f09762dc776e8a227a45d8daaafb  bcprov.jar' \
    'ee7d0eb4e74de70a735f7fb36b604dd5c6ad35720d50b914604db042114a0185  bcutil.jar' | sha256sum -c -
COPY app/parsers/VerifyCms.java .
RUN javac -cp '*' VerifyCms.java

FROM python:3.10-slim-trixie
COPY --from=cms /opt/invoice-cms /opt/invoice-cms

RUN apt-get update && apt-get install -y \
    openssl gcc default-libmysqlclient-dev pkg-config openjdk-21-jre-headless \
    libcairo2 libpango-1.0-0 libpangoft2-1.0-0 libpangocairo-1.0-0 \
    libgdk-pixbuf-2.0-0 libffi8 libjpeg62-turbo libopenjp2-7 \
    libxml2 libxslt1.1 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && openssl version && java -version

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY . /app

EXPOSE 5000

ENTRYPOINT ["python", "manage.py", "runserver"]
