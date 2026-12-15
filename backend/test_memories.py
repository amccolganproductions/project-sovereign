import kuzu
import os
import datetime

def test_memory_system():
    db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "db/kuzu_data"))
    print(f"Connecting to KuzuDB at {db_path}...")
    
    if not os.path.exists(db_path):
        print(f"ERROR: KuzuDB directory does not exist at {db_path}!")
        return

    try:
        db = kuzu.Database(db_path)
        conn = kuzu.Connection(db)
        
        # 1. Fetch Game Date
        date_res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
        game_date = date_res.get_next()[0] if date_res.has_next() else datetime.date(1066, 1, 1)
        print(f"\n[DIAGNOSTICS] Current Game Calendar Date: {game_date}")
        
        # 2. Count Memory Nodes
        total_m = conn.execute("MATCH (m:MemoryNode) RETURN count(m)")
        print(f"[DIAGNOSTICS] Total Memory Nodes in DB: {total_m.get_next()[0] if total_m.has_next() else 0}")
        
        ltm_count = conn.execute("MATCH (m:MemoryNode {memory_type: 'long_term'}) RETURN count(m)")
        print(f"[DIAGNOSTICS] Total Long-Term Memory Nodes: {ltm_count.get_next()[0] if ltm_count.has_next() else 0}")
        
        stm_count = conn.execute("MATCH (m:MemoryNode {memory_type: 'short_term'}) RETURN count(m)")
        print(f"[DIAGNOSTICS] Total Short-Term Memory Nodes: {stm_count.get_next()[0] if stm_count.has_next() else 0}")
        
        # 3. Print Sample NPC Memories
        print("\n=== SAMPLE PROCEDURAL NPC MEMORIES ===")
        chars_res = conn.execute("MATCH (c:Character) RETURN c.id, c.name, c.roles")
        chars = []
        while chars_res.has_next():
            row = chars_res.get_next()
            chars.append({"id": row[0], "name": row[1], "roles": row[2]})
            
        npc_samples = [c for c in chars if "Player" not in c["roles"] and "Player" not in c["name"]]
        if not npc_samples:
            print("No NPCs found in database.")
            return
            
        for npc in npc_samples[:3]:
            print(f"\nNPC: {npc['name']} (ID: {npc['id']})")
            
            # General Long-Term memories (no edge targets)
            ltm_res = conn.execute("""
                MATCH (c:Character {id: $cid})-[:HAS_MEMORY]->(m:MemoryNode {memory_type: 'long_term'})
                WHERE NOT EXISTS { MATCH (m)-[:ABOUT_CHARACTER]->(:Character) }
                RETURN m.subjective_summary, m.importance, m.current_date
                ORDER BY m.importance DESC
                LIMIT 3
            """, {"cid": npc["id"]})
            
            print("  * General Long-Term Memories:")
            has_ltm = False
            while ltm_res.has_next():
                has_ltm = True
                row = ltm_res.get_next()
                print(f"    - [Date: {row[2]}, Importance: {row[1]}/10] '{row[0]}'")
            if not has_ltm:
                print("    (None stored or all are linked to associates)")
                
            # Edge memories (with target characters)
            edge_res = conn.execute("""
                MATCH (c:Character {id: $cid})-[:HAS_MEMORY]->(m:MemoryNode {memory_type: 'long_term'})-[:ABOUT_CHARACTER]->(o:Character)
                RETURN m.subjective_summary, m.importance, m.current_date, o.name
                ORDER BY m.importance DESC
                LIMIT 4
            """, {"cid": npc["id"]})
            
            print("  * Shared Associate Edge Memories:")
            has_edge = False
            while edge_res.has_next():
                has_edge = True
                row = edge_res.get_next()
                print(f"    - [With {row[3]}, Date: {row[2]}, Importance: {row[1]}/10] '{row[0]}'")
            if not has_edge:
                print("    (None stored)")
                
        print("\n[SUCCESS] Memory System diagnostics completed successfully.")
        
        del conn
        del db
    except Exception as e:
        print(f"\n[ERROR] Diagnostic test run failed: {e}")

if __name__ == "__main__":
    test_memory_system()
