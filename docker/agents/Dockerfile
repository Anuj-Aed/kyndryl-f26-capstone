FROM odoo:19.0@sha256:dd9013e669caaa23d26765dc55814655eaeecca7cfc2c265dbabae913bce22fd

USER root
WORKDIR /opt/capstone
COPY requirements.txt /opt/capstone/requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages --target=/opt/capstone/dependencies -r /opt/capstone/requirements.txt
COPY agents /opt/capstone/agents
COPY portauth_chain /opt/capstone/portauth_chain
COPY simulation /opt/capstone/simulation
ENV PYTHONPATH=/opt/capstone/dependencies:/opt/capstone PYTHONDONTWRITEBYTECODE=1
USER odoo
