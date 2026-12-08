# Integración única con Abo

Este es el único dashboard de Abo. Comparte `DATABASE_URL` con el bot y utiliza Discord OAuth2 para el acceso.

El bot actualiza `bot_status` cada 30 segundos. El dashboard muestra su estado real, versión, servidores, usuarios y tiempo activo.

Los paneles de tickets se pueden guardar, publicar, reemplazar y actualizar desde la sección Tickets. Los autoroles continúan sincronizándose con el bot mediante PostgreSQL.
