# Integración única con Abo

Este es el único dashboard de Abo. Comparte `DATABASE_URL` con el bot y utiliza Discord OAuth2 para el acceso.

El bot actualiza `bot_status` cada 30 segundos. El dashboard muestra su estado real, versión, servidores, usuarios y tiempo activo.

Los paneles de tickets se pueden guardar, publicar, reemplazar y actualizar desde la sección Tickets. Los autoroles continúan sincronizándose con el bot mediante PostgreSQL.

La sección Autoroles también permite configurar el **Tag Role**: selecciona el rol de recompensa,
guárdalo y solicita una sincronización de miembros sin usar comandos. La configuración se guarda en
`guild_settings` (`tag_role_role_id`) y el bot consume las solicitudes puntuales mediante
`tag_role_sync_requested`.
