# Reuse the project's pinned Python-capable image; no new runtime dependencies.
FROM odoo:19.0@sha256:dd9013e669caaa23d26765dc55814655eaeecca7cfc2c265dbabae913bce22fd
USER root
WORKDIR /opt/brenner
COPY requirements.txt /tmp/brenner-requirements.txt
RUN pip3 install --break-system-packages --no-cache-dir -r /tmp/brenner-requirements.txt
COPY --chown=odoo:odoo brenner ./brenner
COPY --chown=odoo:odoo portauth_chain ./portauth_chain
ENV PYTHONPATH=/opt/brenner PYTHONDONTWRITEBYTECODE=1
USER odoo
ENTRYPOINT ["python3", "-m", "brenner.server"]
CMD ["--host", "0.0.0.0", "--port", "3300"]
