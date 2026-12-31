FROM python:3.10-slim-trixie AS cms
RUN set -eu; case "$(dpkg --print-architecture)" in \
    amd64) arch=x64; hash=856D0765D2332377F9D7A4AEA76EFDFDE4DE51446E7738DDE2DFDA41DBA9E2A7 ;; \
    arm64) arch=arm64; hash=7A14A385ECA7DC5BEDC1C8AA3D8B765F449ADA30AABE5785A9FD331266EB062D ;; \
    *) exit 1 ;; esac; \
    python -c "import urllib.request; urllib.request.urlretrieve('https://github.com/PowerShell/PowerShell/releases/download/v7.6.3/powershell-7.6.3-linux-$arch.tar.gz', '/tmp/pwsh.tgz')"; \
    echo "$hash  /tmp/pwsh.tgz" | sha256sum -c -; \
    mkdir /opt/pwsh; tar -xzf /tmp/pwsh.tgz -C /opt/pwsh; chmod +x /opt/pwsh/pwsh

FROM python:3.10-slim-trixie
COPY --from=cms /opt/pwsh /opt/pwsh
ENV POWERSHELL_TELEMETRY_OPTOUT=1

RUN apt-get update && apt-get install -y \
    openssl gcc default-libmysqlclient-dev pkg-config libicu76 libgssapi-krb5-2 \
    libcairo2 libpango-1.0-0 libpangoft2-1.0-0 libpangocairo-1.0-0 \
    libgdk-pixbuf-2.0-0 libffi8 libjpeg62-turbo libopenjp2-7 \
    libxml2 libxslt1.1 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && openssl version \
    && ln -s /opt/pwsh/pwsh /usr/local/bin/pwsh \
    && pwsh -NoProfile -NonInteractive -Command '[System.Security.Cryptography.Pkcs.SignedCms]::new() | Out-Null'

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY . /app

EXPOSE 5000

ENTRYPOINT ["python", "manage.py", "runserver"]
