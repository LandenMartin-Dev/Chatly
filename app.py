from server.app import app
from server.init import HOST, PORT


if __name__ == "__main__":
    app.run(host=HOST, port=PORT, debug=False)