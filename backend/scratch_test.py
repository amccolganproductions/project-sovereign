import os
import json
from openai import OpenAI

def run_diagnostic():
    # Connect to running llama-server on 8080
    client = OpenAI(base_url="http://localhost:8080/v1", api_key="not-needed")
    
    # Mock character details matching Section 1 of walkthrough
    player = {
        "id": "char_player",
        "name": "Player (Count)",
        "role_desc": "Player (Count of Oakhaven)",
        "visible_traits": ["Diligent", "Just"]
    }
    liege = {
        "id": "char_liege",
        "name": "Liege (Duke)",
        "role_desc": "Liege (Duke of Valerius)",
        "visible_traits": ["Diligent", "Arbitrary", "Arrogant"]
    }
    father = {
        "id": "char_father",
        "name": "Player's Father",
        "role_desc": "Player's Father (Relative)",
        "visible_traits": ["Honest", "Fickle", "Compassionate"]
    }
    mother = {
        "id": "char_mother",
        "name": "Player's Mother",
        "role_desc": "Player's Mother (Relative)",
        "visible_traits": ["Forgiving", "Compassionate", "Chaste"]
    }
    
    npcs = [liege, father, mother]
    
    # Mock relationships
    rel_data = {
        ("char_liege", "char_player"): {"opinion": 46, "trust": 0, "fear": -20, "attraction": 10},
        ("char_father", "char_player"): {"opinion": 49, "trust": 25, "fear": -5, "attraction": 0},
        ("char_mother", "char_player"): {"opinion": -70, "trust": 25, "fear": -5, "attraction": 0},
    }
    
    characters_context = ""
    last_speaker = player
    for npc in npcs:
        rel_speaker = rel_data.get((npc["id"], "char_player"), {"opinion": 0, "trust": 0, "fear": 0, "attraction": 0})
        rel_player = rel_speaker
        characters_context += (
            f"Character: {npc['name']}\n"
            f"- Role: {npc['role_desc']}\n"
            f"- Traits: {', '.join(npc['visible_traits'])}\n"
            f"- Relationship toward Speaker ({last_speaker['name']}): Opinion: {rel_speaker['opinion']}, Trust: {rel_speaker['trust']}, Fear: {rel_speaker['fear']}, Attraction: {rel_speaker['attraction']}\n"
            f"- Relationship toward Player ({player['name']}): Opinion: {rel_player['opinion']}, Trust: {rel_player['trust']}, Fear: {rel_player['fear']}, Attraction: {rel_player['attraction']}\n\n"
        )
        
    combined_prompt = (
        "You are the Narrative Director for an immersive, historically grounded medieval court and family life-simulator RPG.\n"
        "Your task is to evaluate the conversational urgency (bids) for all present NPCs in response to the last statement.\n\n"
        f"Immediate Dialogue Fragment Just Spoken:\n"
        f"\"{last_speaker['name']}: hello father\"\n\n"
        "Evaluate their urgencies based on the following character details and subjective relationship scores:\n\n"
        f"{characters_context}"
        "For each character, evaluate their internal motive and rate their conversational urgency (bid score) from 0 to 10:\n"
        "- A bid of 10 indicates a high-stakes, dramatic interrupt (interrupt = true).\n"
        "- A bid of 4-9 indicates an active desire to respond.\n"
        "- A bid of 0-3 indicates passive listening or disinterest.\n\n"
        "Important: You must output the raw JSON block directly and immediately. Do NOT write any thinking process, explanations, reasoning, or introductions. Do NOT use `<|think|>` tags. Begin your output immediately with the opening curly brace `{` of the JSON block matching this exact schema:\n"
        "{\n"
        "  \"Character Name\": {\n"
        "    \"bid\": <integer 0-10>,\n"
        "    \"interrupt\": <boolean>,\n"
        "    \"motive\": \"<string: 1-sentence internal justification>\"\n"
        "  },\n"
        "  ...\n"
        "}"
        "\n\nEvaluate and output the JSON bids for all characters."
    )
    
    print("Querying llama-server completions API (strictly forbidding thinking)...")
    try:
        response = client.chat.completions.create(
            model="default",
            messages=[
                {"role": "user", "content": combined_prompt}
            ],
            temperature=0.1,
            max_tokens=400,
            extra_body={"thinking_budget_tokens": 0}
        )
        print("\n--- Raw Response Dump ---")
        print(json.dumps(response.model_dump(), indent=2))
        print("--------------------------\n")
    except Exception as e:
        print(f"API Query Failed with Exception: {e}")

if __name__ == "__main__":
    run_diagnostic()
