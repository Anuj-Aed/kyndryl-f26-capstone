# Kyndryl Fall 2026 Capstone

This project will integrate PortAuth with Odoo through a custom `portauth_odoo` module. The module will verify scoped AI-agent delegation chains before allowing protected purchase-order, vendor-bill, and payment operations. It will also record authorization decisions and Odoo transaction outcomes for auditing.

## Run Odoo

Docker Desktop must be running.

From this project directory, start Odoo and PostgreSQL:

```bash
docker compose up -d
```

Open Odoo at <http://localhost:8069>.

Test database: `portauth_test`

```text
Email: admin
Password: admin
```

## View status and logs

```bash
docker compose ps
docker compose logs -f odoo
```

## Stop the containers

```bash
docker compose down
```

To also delete the local test database and start fresh:

```bash
docker compose down -v
```

Warning: the `-v` command permanently deletes the Docker database volume.
