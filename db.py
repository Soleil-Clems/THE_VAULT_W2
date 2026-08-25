import yaml
with open("config.yaml") as f:
    config = yaml.safe_load(f)

def create_schema(connection):
  with open(config["schema_path"], "r") as f:
    schema = f.read()
    connection.executescript(schema)