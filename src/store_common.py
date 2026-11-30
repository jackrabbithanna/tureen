"""What the repositories share: the connection provider."""


class Repository:
    """Persistence for one area of the schema, over the shared connections."""

    def __init__(self, connections):
        self.connections = connections

    def _get_conn(self):
        return self.connections.connection()

