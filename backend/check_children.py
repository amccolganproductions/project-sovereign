import kuzu
import os
import datetime

db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "db/kuzu_data"))
print(f"Connecting to KuzuDB at {db_path}...")
try:
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    
    # Query current game date
    date_res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    game_date = date_res.get_next()[0] if date_res.has_next() else datetime.date(1066, 1, 1)
    print(f"Game Date: {game_date}")
    
    # Query characters under 13
    print("\nChildren under 13 in KuzuDB:")
    res = conn.execute("""
        MATCH (c:Character) 
        RETURN c.name, c.dob, c.gender, c.sexuality, c.visible_traits, c.hidden_traits, c.goals, c.id, c.is_noble, c.physical_description, c.personality_description, c.clothing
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
        phys_desc = row[9]
        pers_desc = row[10]
        clothing = row[11]
        
        age = game_date.year - dob.year - ((game_date.month, game_date.day) < (dob.month, dob.day))
        
        if age < 13:
            print(f"\n- Name: {name} | Age: {age} | Gender: {gender} | Sexuality: {sexuality} | Noble: {is_noble}")
            print(f"  * Visible Traits: {vis}")
            print(f"  * Hidden Traits: {hid}")
            print(f"  * Physical Description: {phys_desc}")
            print(f"  * Personality Description: {pers_desc}")
            print(f"  * Clothing: {clothing}")
            print(f"  * Goals: {goals}")
            print(f"  * Secret: {secret}")
            count += 1
        
    print(f"\nTotal children under 13: {count}")
    
except Exception as e:
    print(f"Error querying KuzuDB: {e}")
