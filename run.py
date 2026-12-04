# -*- coding: utf-8 -*-
import os
from app import create_app

app = create_app()

if __name__ == "__main__":
    port = int(os.getenv("PORT", "5950"))
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
