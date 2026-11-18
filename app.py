"""Entry point: ``python app.py`` (dev) or ``gunicorn app:app`` (Railway)."""
import os

from timeclock import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5050)), debug=True)
