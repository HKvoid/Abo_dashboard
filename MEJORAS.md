# Mejoras del dashboard Abo


## Tickets

El dashboard incorpora un editor de panel con título, descripción y hasta 10 botones configurables con emoji y texto, además de su vista previa. También muestra métricas de tickets abiertos, asignados, cerrados y totales, permite filtrar y buscar, y presenta solicitante, canal, staff asignado y detalles al abrir un ticket.

La configuración del editor se persiste en `guild_settings` con las claves `ticket_panel_title`, `ticket_panel_description` y `ticket_panel_buttons`.

## Despliegue e integración

`Pillow` se agregó a `requirements.txt`; el `buildCommand` existente de Render instalará esa dependencia. En Render, las URLs de imagen se construyen con `RENDER_EXTERNAL_URL`; para otro hosting se puede definir `PUBLIC_BASE_URL` con el origen HTTPS público del dashboard, sin `/` final. El usuario de PostgreSQL necesita permiso para crear `dashboard_uploads` durante la primera carga.

**Integración actual:** el dashboard comparte Neon con el bot y puede publicar o actualizar directamente los paneles de tickets mediante la API de Discord. El bot conserva las vistas persistentes para que los botones funcionen después de reinicios.
