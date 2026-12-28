
## Acceso con Discord OAuth2

El dashboard permite iniciar sesión con la cuenta de Discord y muestra únicamente los servidores donde se cumplen ambas condiciones: Abo está instalado y la cuenta es propietaria o tiene `Administrador`/`Gestionar servidor`.

Crea una aplicación en el [Discord Developer Portal](https://discord.com/developers/applications), entra en **OAuth2 > General** y registra exactamente:

```text
https://TU-DOMINIO/auth/callback
```

Configura estas variables en Railway:

```env
DISCORD_CLIENT_ID=ID_DE_LA_APLICACION
DISCORD_CLIENT_SECRET=SECRETO_DE_LA_APLICACION
DISCORD_REDIRECT_URI=https://TU-DOMINIO/auth/callback
FLASK_SESSION_SECRET=una-clave-larga-y-aleatoria
```

El scope usado es `identify guilds`. `BOT_TOKEN` se utiliza para comprobar que Abo está presente en cada servidor. El acceso al dashboard se realiza exclusivamente mediante Discord OAuth2.

El dashboard está preparado para Railway. Configura también `DATABASE_URL`, `BOT_TOKEN` y `PUBLIC_BASE_URL` en las variables del servicio. El comando de inicio es:

```bash
gunicorn dashboard:app -c gunicorn_config.py
```

Los roles de comandos y los roles que `/scan` debe revisar se seleccionan desde el dashboard. `/scan` usa una ventana de 10 días y requiere al menos un rol configurado. Los tickets no generan transcripciones.

## Sesión persistente

La sesión dura 30 días (configurable con `SESSION_DAYS`) y se renueva con el uso. Mantén `FLASK_SESSION_SECRET` fijo en Railway: si lo cambias, todas las sesiones se cierran.

## Sección Rumi

El dashboard incluye la sección **Rumi** para configurar su canal creador, categoría, nombre, límite y privacidad de salas, panel de botones, bienvenida, despedida, canales de bromas, recompensas por nivel, canales sin XP y memoria pública. Las tablas `rumi_*` y `shared_*` se crean automáticamente (`rumi_schema.sql`). La publicación del panel se hace mediante un evento `publish_panel` que Rumi procesa en menos de 30 segundos.
