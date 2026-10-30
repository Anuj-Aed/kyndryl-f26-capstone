FROM odoo:19.0@sha256:dd9013e669caaa23d26765dc55814655eaeecca7cfc2c265dbabae913bce22fd
USER root
COPY requirements.txt /tmp/brenner-requirements.txt
RUN pip3 install --break-system-packages --no-cache-dir --target=/opt/brenner/dependencies -r /tmp/brenner-requirements.txt
WORKDIR /opt/capstone
ENV PYTHONPATH=/opt/brenner/dependencies:/opt/capstone PYTHONDONTWRITEBYTECODE=1
USER odoo
