import kuzu
import os

db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "db/kuzu_data"))
print(f"Connecting to DB at {db_path}...")
db = kuzu.Database(db_path)
conn = kuzu.Connection(db)

# 1. Count placeholder characters
res = conn.execute("MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = true RETURN count(*)")
count = res.get_next()[0]
print(f"Total placeholder characters in DB: {count}")

# 2. Count non-placeholder characters
res_non = conn.execute("MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false RETURN count(*)")
count_non = res_non.get_next()[0]
print(f"Total fully generated premium characters in DB: {count_non}")

# 3. Check LOCATED_IN relationships for placeholders
res_loc = conn.execute("MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode) WHERE coalesce(c.is_placeholder, false) = true RETURN count(*)")
count_loc = res_loc.get_next()[0]
print(f"Placeholder characters with LOCATED_IN edges to houses: {count_loc}")

# 4. Check family relationships between placeholders
res_fam = conn.execute("MATCH (a:Character)-[r:MARRIED_TO]->(b:Character) WHERE coalesce(a.is_placeholder, false) = true RETURN count(*)")
count_fam = res_fam.get_next()[0]
print(f"Placeholder MARRIED_TO edges: {count_fam}")

res_child = conn.execute("MATCH (a:Character)-[r:IS_PARENT_OF]->(b:Character) WHERE coalesce(a.is_placeholder, false) = true RETURN count(*)")
count_child = res_child.get_next()[0]
print(f"Placeholder IS_PARENT_OF edges: {count_child}")

del conn
del db
