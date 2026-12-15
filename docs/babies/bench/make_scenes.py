"""Write the Babies Epic A/B look-bench scenes (world: blackwatergard-392a3f).

    <MAIN>/backend/.venv/Scripts/python.exe docs/babies/bench/make_scenes.py <out.json> [all|pose,...]
    <MAIN>/backend/.venv/Scripts/python.exe game/tools/look_bench.py --bodies --world blackwatergard-392a3f \\
        --scenes <out.json> --backend-port 8065 --vite-port 5195 --out docs/babies/shots/after
"""
import json
import math
import sys

FORT = "loc_b1ab6a96-0802-4caa-8a2f-e04e534fedb1"   # Cinderfall Keep
WIFE = "e108899f-0700-40de-a8e2-99c4920118a6"       # Fiona of Cinderfall (0w non-pregnant)
PREG_MID = "e36e7836-4c23-4745-a666-d62d3c6fe2fa"   # Sarra of Cinderfall (staged ~26w mid-term)
PREG = "78bc360b-3573-496d-b707-9ea42e14fbc5"       # Eadgyth Turner (staged ~38w late-term)
KID = "a51e6e05-562c-4463-9572-db72405defb3"        # Leif Ashby (age 2 toddler)
CHAPEL = "loc_d16cce51-dee5-47ac-8dd7-0feca9155f30"
HP = math.pi / 2

LIB = (f"const WIFE='{WIFE}',PREG_MID='{PREG_MID}',PREG='{PREG}',KID='{KID}',CHAPEL='{CHAPEL}',HP=Math.PI/2,"
       "S=window.__sovereign,B=window.__sovereignBinds;"
       "const sleep=(ms)=>new Promise((r)=>setTimeout(r,ms));"
       "const fy=()=>(B.bodies().player?.y??1.05)-1.05;"
       "const orig=()=>{if(!window.__bbOrig){const p=B.bodies().player;window.__bbOrig={x:p.x-1.0,z:p.z+1.35}}return window.__bbOrig};"
       "const clean=()=>{const sc=S.scene();for(const h of(window.__bb||[]))try{h.dispose()}catch{};window.__bb=[];"
       "if(window.__bbAim){sc.onBeforeRenderObservable.remove(window.__bbAim);window.__bbAim=null}"
       "for(const n of sc.transformNodes)if(n.name.startsWith('wisp:live:')||n.name==='wisp:player')n.setEnabled(true)};"
       "const trackMeshes=(sc)=>{const s0=new Set(sc.meshes);return()=>window.__bb.push({dispose:()=>{for(const m of[...sc.meshes])if(!s0.has(m))try{m.dispose(false,false)}catch{}}})};"
       "const cam=(x,y,z,r,a,b,keep=[])=>{const sc=S.scene(),fn=()=>{const rig=sc.metadata.rig,c=rig.camera;"
       "rig.cinematicHold=true;rig.setBetaOverride?.(b);c.target.set(x,y,z);rig.targetGoal.set(x,y,z);"
       "c.radius=rig.radiusGoal=r;c.alpha=rig.alphaGoal=a;c.beta=b;"
       "for(const n of sc.transformNodes)if(n.name.startsWith('wisp:live:')||n.name==='wisp:player'){"
       "const on=keep.some((k)=>n.name.includes(k));if(n.isEnabled()!==on)n.setEnabled(on)}"
       "for(const t of sc.textures)if(t.name==='labels'&&t.layer)t.layer.isEnabled=false};"
       "window.__bbAim=sc.onBeforeRenderObservable.add(fn);fn()};"
       "const waitBodies=async(ids)=>{const be=new URLSearchParams(location.search).get('backend');"
       "for(let i=0;i<55;i++){try{const d=await(await fetch(be+'/api/body/status?ids='+ids.join(','))).json();"
       "const st=d.bodies||d;if(ids.every((id)=>st[id]?.ready)){window.dispatchEvent(new CustomEvent('sovereign:time'));await sleep(2200);return true}}catch{}"
       "await sleep(1000)}return false};"
       "const ensureCast=async(want)=>{const be=new URLSearchParams(location.search).get('backend');"
       "const rm=await(await fetch(be+'/api/room')).json();const room=rm.player_room;"
       "for(const c of want){await fetch(be+'/api/dev/place/'+c+'/'+room+'?pin_minutes=900');"
       "await fetch(be+'/api/hail',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({npc_id:c})}).catch(()=>{})}"
       "for(const c of Object.keys(B.bodies()))if(c!=='player'&&!want.includes(c))await fetch(be+'/api/dev/place/'+c+'/'+CHAPEL+'?pin_minutes=900');"
       "window.dispatchEvent(new CustomEvent('sovereign:time'));"
       "for(let i=0;i<40&&!want.every((c)=>B.bodies()[c]);i++)await sleep(250);"
       "await waitBodies(want)};"
       "const carry=(on)=>{if(!window.__bbFetch){window.__bbFetch=window.fetch.bind(window);"
       "window.fetch=async(u,o)=>{const r=await window.__bbFetch(u,o);const s=String(u);"
       "if(window.__bbPending&&s.includes('/api/infant/pending_namings')){"
       "return new Response(JSON.stringify({ok:true,items:[{child_id:'bench_newborn',gender:'F',mother_id:WIFE,"
       "mother_name:'Fiona of Cinderfall',dob:'Spring 1067',suggested_first:'Edith',house_suffix:'of Cinderfall',"
       "godparent_options:[{id:WIFE,name:'Fiona of Cinderfall',role:'Lady'}]}]}),{status:200,headers:{'content-type':'application/json'}})}"
       "if(window.__bbCarry&&s.includes('/api/room')&&!s.includes('/api/room/')){const d=await r.clone().json();"
       "const who=window.__bbCarry==='player'?d.player.id:WIFE;"
       "const b={id:'bench_babe',name:'Aldith',age:0,gender:'F',mother_id:WIFE,carrier_id:who,station_id:null,"
       "mood:'sleeping',complexion:'fair',swaddle_hex:'#E6D6B8',band_hex:'#8E3B32',bonnet_hex:'#EFE6D2',is_noble:true};"
       "d.infants=[b];if(who===d.player.id){d.player.carrying_infant_id=b.id;d.player.carrying_infant_name=b.name;d.player.carrying_infant=b}"
       "return new Response(JSON.stringify(d),{status:r.status,headers:{'content-type':'application/json'}})}return r}}"
       "window.__bbCarry=on;window.dispatchEvent(new CustomEvent('sovereign:time'))};\n")

INFANT_CLOSEUP = LIB + (
    "clean();carry(false);const sc=S.scene(),doneTrack=trackMeshes(sc),y=fy(),o=orig(),x0=o.x,z0=o.z,lv=y>2?1:0;"
    "const be=new URLSearchParams(location.search).get('backend');"
    "Promise.all([PREG,KID].map((c)=>fetch(be+'/api/hail',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({npc_id:c})}).catch(()=>{})))"
    ".then(()=>fetch(be+'/api/body/status?ids='+[WIFE,PREG,KID].join(',')).catch(()=>{}));"
    "const {createInfantMesh}=await import('/src/render/infantMesh.ts');"
    "const {PropKit}=await import('/src/tiers/interiorProps.ts');"
    "const kit=new PropKit(sc);kit.place('swaddle',lv,x0-0.55,y,z0,Math.PI,false);kit.showLevels(lv,[]);"
    "for(const [dx,info] of [[-0.15,{id:'b1',name:'Aldith',complexion:'fair',is_noble:true,mood:'sleeping'}],"
    "[0.25,{id:'b2',name:'Wulf',complexion:'olive',swaddle_hex:'#DDD2BA',band_hex:'#4E6B8A',is_noble:false,mood:'awake'}],"
    "[0.65,{id:'b3',name:'Edith',complexion:'tan',band_hex:'#3F6B4A',is_noble:true,mood:'fussing'}]]){"
    "const h=await createInfantMesh(sc,info);h.root.position.set(x0+dx,y,z0);h.root.rotation.y=Math.PI;window.__bb.push(h)}"
    "doneTrack();cam(x0+0.05,y+0.14,z0,1.35,-HP+0.35,0.92);await sleep(900);"
)

CRADLES_AB = LIB + (
    "clean();carry(false);const sc=S.scene(),doneTrack=trackMeshes(sc),y=fy(),o=orig(),x0=o.x,z0=o.z,lv=y>2?1:0;"
    "const {createInfantMesh}=await import('/src/render/infantMesh.ts');"
    "const {PropKit,propSurfaces}=await import('/src/tiers/interiorProps.ts');"
    "const sy=propSurfaces('cradle').seatY??0.42;const kit=new PropKit(sc);"
    "for(const [dx,gentle,room,info] of [[-0.62,true,'noble-nursery',{id:'cn',name:'Aldith',complexion:'fair',is_noble:true}],"
    "[0.62,false,'town-chamber',{id:'cc',name:'Wulf',complexion:'olive',is_noble:false}]]){"
    "kit.place('cradle',lv,x0+dx,y,z0,Math.PI,false,{variety:{room,gentle}});"
    "const b=await createInfantMesh(sc,info);b.root.position.set(x0+dx,y+sy,z0);b.root.rotation.y=Math.PI;window.__bb.push(b)}"
    "kit.showLevels(lv,[]);doneTrack();cam(x0,y+0.42,z0,2.25,-HP+0.42,0.92);await sleep(900);"
)

CARRY_STANDING = LIB + (
    "clean();await ensureCast([WIFE]);carry('wife');const o=orig(),x0=o.x,z0=o.z,y=fy();"
    "B.stage({a:'player',b:WIFE,verb:null,place:{b:[x0,z0,0]}});await sleep(2200);"
    "const w=B.bodies()[WIFE];cam(w.x,y+0.96,w.z,2.15,HP+0.38,1.28,[WIFE]);await sleep(1000);"
)

CARRY_WALKING = LIB + (
    "clean();const be=new URLSearchParams(location.search).get('backend');"
    "const pid=(await(await fetch(be+'/api/room')).json()).player.id;"
    "fetch(be+'/api/body/status?ids='+WIFE).catch(()=>{});"
    "await waitBodies([pid]);carry('player');const o=orig(),x0=o.x,z0=o.z,y=fy();"
    "B.stage({a:'player',b:WIFE,verb:null,place:{a:[x0+0.9,z0,-HP]}});await sleep(1800);"
    "const sc=S.scene();"
    "const fn=()=>{const p=B.bodies().player,rig=sc.metadata.rig,c=rig.camera;"
    "rig.cinematicHold=true;rig.setBetaOverride?.(1.24);c.target.set(p.x,y+0.95,p.z);rig.targetGoal.set(p.x,y+0.95,p.z);"
    "c.radius=rig.radiusGoal=2.35;c.alpha=rig.alphaGoal=HP+0.55;c.beta=1.24;"
    "for(const n of sc.transformNodes)if(n.name.startsWith('wisp:live:')||n.name==='wisp:player'){"
    "const on=n.name==='wisp:player';if(n.isEnabled()!==on)n.setEnabled(on)}"
    "for(const t of sc.textures)if(t.name==='labels'&&t.layer)t.layer.isEnabled=false};"
    "window.__bbAim=sc.onBeforeRenderObservable.add(fn);fn();"
    "window.__sovereignWalkTo?.(x0-1.0,z0);await sleep(650);"
)

CARRY_SEATED = LIB + (
    "clean();await ensureCast([WIFE]);carry('wife');await sleep(1400);const y=fy();"
    "const st=B.stations();"
    "const bd=st.find((s)=>/Bench/i.test(s.name))||st.find((s)=>/Chair|Stool|Bed/i.test(s.name));"
    "if(bd){B.stage({a:'player',b:WIFE,verb:null,variant:null,by:null,on:null,nature:'tender',away:null,stations:{b:[bd.id,'seat']}});await sleep(2800)}"
    "const sc=S.scene(),fyaw=(bd?.seat?.faceYaw??bd?.faceYaw??0);"
    "const fn=()=>{const w=B.bodies()[WIFE];if(!w)return;const rig=sc.metadata.rig,c=rig.camera;"
    "rig.cinematicHold=true;rig.setBetaOverride?.(1.24);c.target.set(w.x,y+0.85,w.z);rig.targetGoal.set(w.x,y+0.85,w.z);"
    "c.radius=rig.radiusGoal=1.98;c.alpha=rig.alphaGoal=HP-fyaw+0.48;c.beta=1.24;"
    "for(const n of sc.transformNodes)if(n.name.startsWith('wisp:live:')||n.name==='wisp:player'){"
    "const on=n.name.includes(WIFE);if(n.isEnabled()!==on)n.setEnabled(on)}"
    "for(const t of sc.textures)if(t.name==='labels'&&t.layer)t.layer.isEnabled=false};"
    "window.__bbAim=sc.onBeforeRenderObservable.add(fn);fn();await sleep(1200);"
)

PREGNANCY_STAGES = LIB + (
    "clean();carry(false);await ensureCast([WIFE,PREG_MID,PREG]);const o=orig(),x0=o.x,z0=o.z,y=fy();"
    "B.stage({a:WIFE,b:PREG_MID,verb:null,place:{a:[x0,z0-0.62,0],b:[x0,z0,0]}});"
    "B.stage({a:WIFE,b:PREG,verb:null,place:{a:[x0,z0-0.62,0],b:[x0,z0+0.62,0]}});await sleep(1800);"
    "cam(x0,y+0.93,z0,2.55,0.08,1.38,[WIFE,PREG_MID,PREG]);await sleep(1000);"
)

TODDLER_ANNY = LIB + (
    "clean();carry(false);await ensureCast([WIFE,KID]);const o=orig(),x0=o.x+0.85,z0=o.z-0.25,y=fy();"
    "B.stage({a:WIFE,b:KID,verb:null,place:{a:[x0-0.42,z0,0],b:[x0+0.42,z0,0]}});await sleep(1600);"
    "const w=B.bodies()[WIFE],k=B.bodies()[KID];const cx=k?(w.x+k.x)/2:w.x,cz=k?(w.z+k.z)/2:w.z;"
    "cam(cx,y+0.82,cz,2.40,HP+0.25,1.22,k?[WIFE,KID]:[WIFE]);await sleep(1000);"
)

UI_SCALE_1X = LIB + (
    "clean();window.__bbPending=true;carry('player');const o=orig(),y=fy();"
    "B.stage({a:'player',b:WIFE,verb:null,place:{a:[o.x,o.z,0]}});await sleep(1600);"
    "const ui=document.getElementById('ui');if(ui){ui.style.zoom='1';ui.style.setProperty('--ui-scale','1')}"
    "const pl=B.bodies().player;cam(pl.x,y+0.95,pl.z,2.6,HP+0.35,1.22,['wisp:player']);await sleep(800);"
)

UI_SCALE_2X = LIB + (
    "clean();window.__bbPending=true;carry('player');const o=orig(),y=fy();"
    "B.stage({a:'player',b:WIFE,verb:null,place:{a:[o.x,o.z,0]}});await sleep(1200);"
    "const ui=document.getElementById('ui');if(ui){ui.style.zoom='2';ui.style.setProperty('--ui-scale','2')}"
    "const pl=B.bodies().player;cam(pl.x,y+0.95,pl.z,2.6,HP+0.35,1.22,['wisp:player']);await sleep(800);"
)

POSES = [
    ("infant_closeup", INFANT_CLOSEUP),
    ("cradles_ab", CRADLES_AB),
    ("carry_walking", CARRY_WALKING),
    ("carry_standing", CARRY_STANDING),
    ("carry_seated", CARRY_SEATED),
    ("pregnancy_stages", PREGNANCY_STAGES),
    ("toddler_anny", TODDLER_ANNY),
]

UI_POSES = [
    ("ui_scale_1x", UI_SCALE_1X),
    ("ui_scale_2x", UI_SCALE_2X),
]


def scenes(include_ui=False):
    plist = list(POSES) + (list(UI_POSES) if include_ui else [])
    return [{
        "tier": "interior", "keep_of": FORT, "id": None, "standAt": None, "party": [WIFE],
        "key": "babies_hall", "label": "Cinderfall Keep Great Hall (Babies A/B)", "standRoom": "Great Hall",
        "poses": [{"name": n, "target": "room:Great Hall", "radius": 6.5, "alpha": -HP, "beta": 0.95,
                   "before": js, **({"showUi": True} if n.startswith("ui_scale_") else {})}
                  for n, js in plist],
    }]


def stage_pregnancy(kuzu_path: str) -> None:
    """Advance PREG_MID (~26w, pregnant=0.50) and PREG (~38w, pregnant=1.00) on a throwaway world copy."""
    import datetime
    import kuzu
    db = kuzu.Database(kuzu_path)
    conn = kuzu.Connection(db)
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.current_date LIMIT 1")
        today = res.get_next()[0] if res.has_next() else datetime.date(1066, 1, 1)
        for cid, days_gone in ((PREG_MID, 182), (PREG, 266)):
            since = today - datetime.timedelta(days=days_gone)
            due = today + datetime.timedelta(days=280 - days_gone)
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.pregnant_since = $s, c.pregnant_due = $d",
                {"id": cid, "s": since, "d": due},
            )
    finally:
        conn.close()
        db.close()
    print(f"staged pregnancy (PREG_MID=26w, PREG=38w) on {kuzu_path}")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--stage-pregnancy":
        stage_pregnancy(sys.argv[2])
        raise SystemExit(0)
    arg = sys.argv[2] if len(sys.argv) > 2 else ""
    include_ui = (arg == "all") or any(p.startswith("ui_scale_") for p in arg.split(",") if p)
    only = None if arg in ("", "all") else set(arg.split(","))
    sc = scenes(include_ui=include_ui)
    if only:
        sc[0]["poses"] = [p for p in sc[0]["poses"] if p["name"] in only]
    doc = {"world": {"id": "blackwatergard-392a3f"}, "options": {"bodies": True}, "prefetch": [], "scenes": sc}
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)
    print(f"{sum(len(s['poses']) for s in sc)} poses -> {sys.argv[1]}")
