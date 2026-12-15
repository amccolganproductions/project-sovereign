import kuzu
import os
import datetime

from db import world_paths
db_path = world_paths.db_file()
print(f"Connecting to KuzuDB at {db_path}...")
try:
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    
    # Query current game date
    date_res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    game_date = date_res.get_next()[0] if date_res.has_next() else datetime.date(1066, 1, 1)
    print(f"Game Date: {game_date}")
    
    # Query characters under 13
    print("\nCharacters in KuzuDB:")
    res = conn.execute("""
        MATCH (c:Character) 
        RETURN c.name, c.dob, c.gender, c.sexuality, c.visible_traits, c.hidden_traits, c.goals, c.id, c.is_noble
    """)
    
    count = 0
    while res.has_next():
        row = res.get_next()
        name = row[0]
        dob = row[1]
        gender = row[2]
        sexuality = row[3]
        vis = row[4]
        hid = row[5]
        goals = row[6]
        from db import secret_store as _ss
        secret = _ss.joined(_ss.read(conn, row[7]))   # Deeds (db/deeds.py)
        is_noble = row[8]
        
        age = game_date.year - dob.year - ((game_date.month, game_date.day) < (dob.month, dob.day))
        
        # Format printing
        print(f"- {name} | Age: {age} | Gender: {gender} | Sex: {sexuality} | Noble: {is_noble}")
        print(f"  * Visible: {vis}")
        print(f"  * Hidden: {hid}")
        print(f"  * Goals: {goals}")
        print(f"  * Secret: {secret}")
        count += 1
        
    print(f"\nTotal characters: {count}")
    
    # Query HEIR_TO line of succession
    print("\nLine of Succession relations:")
    heir_res = conn.execute("""
        MATCH (c:Character)-[r:HEIR_TO]->(t:TitleNode)
        RETURN c.name, t.name, r.line_of_succession
        ORDER BY t.name, r.line_of_succession
    """)
    while heir_res.has_next():
        row = heir_res.get_next()
        print(f"  * {row[0]} -> {row[1]} (Rank: {row[2]})")
        
except Exception as e:
    print(f"Error querying KuzuDB: {e}")
