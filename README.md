# Abo Dashboard

Dashboard único de Abo. Se enlaza con el bot mediante PostgreSQL/Neon, no mediante archivos Python compartidos.

## Ejecución

```bash
pip install -r requirements.txt
gunicorn dashboard:app -c gunicorn_config.py
```

Configura `DATABASE_URL`, `DASHBOARD_SECRET` y `BOT_TOKEN`. Al iniciar, el dashboard aplica `dashboard_schema.sql` y crea las tablas necesarias.

La interfaz se sirve desde la misma URL que la API; deja vacía la URL de API en el login para usar el mismo origen.

Consulta `INTEGRACION-BOT.md` para enlazarlo con el bot.
