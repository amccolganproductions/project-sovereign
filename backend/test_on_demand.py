import kuzu
import os
import json
import time
from fastapi.testclient import TestClient

# Import the FastAPI app from main.py
from main import app, conn, character_locations

def test_on_demand_generation():
    with TestClient(app) as client:
        # Allow local Llama server to load into VRAM
        print("Waiting 30 seconds for local AI server to initialize and load model...")
        time.sleep(30)
        
        # 1. Find a residential structure that contains rooms and has placeholder characters
        print("Finding a residential structure with placeholders...")
        res = conn.execute("""
            MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode)<-[:CONTAINS]-(set:LocationNode)
            WHERE coalesce(c.is_placeholder, false) = true AND s.type = 'Structure'
            RETURN s.id, count(c) as char_count
            LIMIT 1
        """)
        if not res.has_next():
            print("No residential structure with placeholders found.")
            return
            
        struct_id, char_count = res.get_next()
        print(f"Found structure '{struct_id}' with {char_count} placeholder characters.")
        
        # Get all placeholder character IDs in this structure before generation
        pre_res = conn.execute("""
            MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $sid})
            RETURN c.id, c.name, c.gender, c.dob
        """, {"sid": struct_id})
        placeholders_pre = []
        while pre_res.has_next():
            row = pre_res.get_next()
            placeholders_pre.append({"id": row[0], "name": row[1]})
            
        print("Placeholders before meeting:")
        for p in placeholders_pre:
            print(f"  - {p['name']} ({p['id']})")
            
        # Get one of the rooms inside this structure
        room_res = conn.execute("""
            MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(r:LocationNode)
            WHERE r.type = 'Room'
            RETURN r.id
            LIMIT 1
        """, {"sid": struct_id})
        if not room_res.has_next():
            # Fallback to structure ID if it has no rooms
            room_id = struct_id
        else:
            room_id = room_res.get_next()[0]
            
        print(f"Player will travel to room: '{room_id}'")
        
        # 2. Get player ID
        player_res = conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles OR c.name CONTAINS 'Player' RETURN c.id")
        player_id = player_res.get_next()[0]
        
        # 3. Simulate traveling to that room
        character_locations[player_id] = room_id
        print(f"Moved player to room '{room_id}'.")
        
        # 4. Trigger `/api/room` to meet them and run the AI generator
        print("Calling /api/room to meet and generate characters on demand...")
        # This might take a few seconds as the local Llama server loads and runs
        response = client.get("/api/room")
        print(f"Response status code: {response.status_code}")
        assert response.status_code == 200
        
        data = response.json()
        
        # 5. Verify the characters are now generated in KuzuDB
        print("\nVerifying character details in KuzuDB after generation:")
        for p in placeholders_pre:
            char_res = conn.execute("""
                MATCH (c:Character {id: $cid})
                RETURN c.name, c.is_placeholder, c.goals, c.personality_description, c.physical_description, c.id
            """, {"cid": p["id"]})
            assert char_res.has_next()
            name, is_placeholder, goals, pers_desc, phys_desc, _cid = char_res.get_next()
            from db import secret_store as _ss
            secret = _ss.joined(_ss.read(conn, _cid))   # Deeds (db/deeds.py)
            print(f"Character: {name}")
            print(f"  - is_placeholder: {is_placeholder}")
            print(f"  - goals: {goals}")
            print(f"  - personality: {pers_desc}")
            print(f"  - physical: {phys_desc}")
            print(f"  - secret: {secret}")
            assert is_placeholder is False
            assert len(goals) == 3
            assert len(pers_desc) > 0
            assert len(phys_desc) > 0
            assert len(secret) > 0
            
        # Check if memories were generated for them
        mem_res = conn.execute("""
            MATCH (c:Character)-[:HAS_MEMORY]->(m:MemoryNode)
            WHERE c.id IN $cids
            RETURN c.name, m.subjective_summary, m.importance
        """, {"cids": [p["id"] for p in placeholders_pre]})
        print("\nGenerated Memories:")
        while mem_res.has_next():
            row_m = mem_res.get_next()
            print(f"  - {row_m[0]} memory: '{row_m[1]}' (importance: {row_m[2]})")
            
        print("\nTest completed successfully!")

if __name__ == "__main__":
    test_on_demand_generation()
