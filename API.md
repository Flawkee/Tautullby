# Tautullby API reference

The API is available on your Tautullby instance at `/api/v2`. Integrations use the existing command and response field names. Item, library, and user identifiers refer to Emby data.

Read the generated reference with the `docs` command. Replace `YOUR-API-KEY` with the Tautullby key from **Settings → Web Interface**.

~~~sh
curl "http://localhost:8181/api/v2?apikey=YOUR-API-KEY&cmd=docs"
~~~

You can also build the [documentation website](website/README.md).
