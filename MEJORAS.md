# Mejoras del dashboard Abo


## Tickets

El dashboard incorpora un editor de panel con título, descripción y hasta 10 botones configurables con emoji y texto, además de su vista previa. También muestra métricas de tickets abiertos, asignados, cerrados y totales, permite filtrar y buscar, y presenta solicitante, canal, staff asignado y detalles al abrir un ticket.

La configuración del editor se persiste en `guild_settings` con las claves `ticket_panel_title`, `ticket_panel_description` y `ticket_panel_buttons`.

## Despliegue e integración

`Pillow` está incluido en `requirements.txt`; Railway instalará la dependencia durante el build. Define `PUBLIC_BASE_URL` con el origen HTTPS público del dashboard, sin `/` final. El usuario de PostgreSQL necesita permiso para crear `dashboard_uploads` durante la primera carga.

**Integración actual:** el dashboard comparte Neon con el bot y puede publicar o actualizar directamente los paneles de tickets mediante la API de Discord. El bot conserva las vistas persistentes para que los botones funcionen después de reinicios.

Los tickets ya no generan ni guardan transcripciones; al cerrarlos se actualiza su estado y se elimina el canal. Los roles de comandos y los roles que `/scan` revisa se administran desde el dashboard mediante sus IDs de Discord. `/scan` considera los últimos 10 días.

Los paneles de autoroles incluyen el modo **Solo uno**. Cuando se activa, cada usuario puede conservar como máximo un rol de ese panel: al elegir otro, Abo retira los anteriores y asigna el nuevo.

## Rediseño del Resumen (tema negro + cian #16e6f5)

- Nueva paleta negro/cian `#16e6f5` en todo el dashboard.
- Resumen con gráfico de tickets y warns de los últimos 14 días, variación vs semana anterior y feed de actividad (`/api/overview`, `/api/activity`).
- Usuarios con nombre y avatar en lugar de IDs (`/api/users`, requiere `BOT_TOKEN`; con caché en memoria).
- Nombre e ícono del servidor, selector de servidor en la barra superior y punto de estado real del bot.
- Menú hamburguesa en móvil y skeleton loaders.
