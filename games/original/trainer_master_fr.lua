-- Trainer Master: FireRed (US 1.0/1.1), stages 1-2. One copy per mGBA window.
local puppet = dofile((debug.getinfo(1,"S").source:match("^@(.*[\\/])") or "").."puppet.lua")
local P2_NO_TRAINERS = true   -- marks every trainer and Gym Leader as beaten in P2's game (this is saved)
local PLAYER = 0   -- assigned by the hub: first window to connect is P1
local r8 = function(a) return emu:read8(a) end
local r16 = function(a) return emu:read16(a) end
local r32 = function(a) return emu:read32(a) end
local OFF                                            -- revision shift for ROM tables, set once a game runs
local PCOUNT,PARTY,ENEMY,MONS = 0x02024029,0x02024284,0x0202402C,0x02023BE4
local FLAGS,OPP,INBATTLE,STORAGE = 0x02022B4C,0x020386AE,0x030030F0+0x439,0x03005010
local CHOSEN,ACTION,BSTRUCT = 0x02023DC4,0x02023D7C,0x02023FE8   -- from pret's symbol file
local PERMS={"GAEM","GAME","GEAM","GEMA","GMAE","GMEA","AGEM","AGME","AEGM","AEMG","AMGE","AMEG",
 "EGAM","EGMA","EAGM","EAMG","EMGA","EMAG","MGAE","MGEA","MAGE","MAEG","MEGA","MEAG"}
local sock,buf,frame,age,hold = nil,"",0,0,false
local money_due,boost,alive = 0,nil,{}                 -- P2 rewards waiting to be applied; P1 Pokemon still standing
local keys = nil                                     -- P1's key items and story progress
local stage = 0                                      -- post-game progress P1 reported (P2 only)
local champ = false                                  -- true once P1 has beaten the Champion
local cap,p1_badges = nil,nil                        -- level cap, and the badges P1 really has

local function text(a,n)
  local t={}
  for i=0,n-1 do
    local c=r8(a+i); if c==0xFF then break end
    if c>=0xBB and c<=0xD4 then t[#t+1]=string.char(c-0xBB+65)
    elseif c>=0xD5 and c<=0xEE then t[#t+1]=string.char(c-0xD5+97)
    else t[#t+1]=c==0 and " " or c==0xB5 and "m" or c==0xB6 and "f" or "-" end
  end
  return table.concat(t)
end
local function uid(a) return string.format("%08x%08x",r32(a+4),r32(a)) end
local function decode(a)                             -- returns word reader for G/A/E/M blocks
  local pid=r32(a); local key=pid~r32(a+4); local o=PERMS[pid%24+1]
  return function(block,i) return r32(a+32+(o:find(block)-1)*12+i*4)~key end
end
local function info(a)
  local d=decode(a); local sp=d("G",0)&0xFFFF
  if sp<1 or sp>411 or d("M",1)&0x40000000~=0 then return end   -- empty or egg
  local base=0x08254784+OFF+sp*28
  local table_=0x08253AE4+OFF+r8(base+19)*404
  local lv,exp=1,d("G",1)
  while lv<100 and r32(table_+(lv+1)*4)<=exp do lv=lv+1 end
  return d,sp,base,lv
end
local function stats_of(a,d,sp,base,lv)
  local iv,nature,ev = d("M",1), r32(a)%25, {d("E",0),d("E",1)}
  local stats={}
  for k=0,5 do
    local e=(ev[k//4+1]>>((k%4)*8))&255
    local v=(2*r8(base+k)+((iv>>(k*5))&31)+e//4)*lv//100
    if k==0 then v = sp==303 and 1 or v+lv+10
    else
      v=v+5
      local up,down=nature//5,nature%5
      if up~=down then if k-1==up then v=v*110//100 elseif k-1==down then v=v*90//100 end end
    end
    stats[#stats+1]=v
  end
  return stats
end
local function party_hex(a)                          -- 100-byte party struct, full HP
  local d,sp,base,lv=info(a); if not d then return end
  if cap and lv>cap then lv=cap end                 -- over-cap Pokemon fight at the cap
  local t={}
  for i=0,79 do t[#t+1]=string.format("%02x",r8(a+i)) end
  local function le(v,n) for i=0,n-1 do t[#t+1]=string.format("%02x",(v>>(i*8))&255) end end
  le(0,4); le(lv,1); le(255,1)
  local stats=stats_of(a,d,sp,base,lv)
  le(stats[1],2); for _,v in ipairs(stats) do le(v,2) end
  return table.concat(t)
end
local function each_mon(fn)                          -- party then all 14 boxes
  for i=0,math.min(r8(PCOUNT),6)-1 do fn(PARTY+i*100,"Party") end
  local s=r32(STORAGE)
  if s>=0x02000000 and s<0x02038000 then
    for i=0,419 do
      local a=s+4+i*80
      if r32(a)~=0 or r32(a+4)~=0 then fn(a,"Box "..(i//30+1)) end
    end
  end
end
local function moves_of(a)
  local d=decode(a); local t={}
  for k=0,3 do
    local id=(d("A",k//2)>>((k%2)*16))&0xFFFF
    if id>0 and id<355 then t[#t+1]={id,text(0x08247094+OFF+id*13,13)} end
  end
  return t
end
local function send(s)
  if not sock then return end
  local i=1
  while i<=#s do
    local last_=sock:send(s,i)
    if not last_ then sock=nil return end
    i=last_+1
  end
end

local HEAL={[13]={"Potion",20},[22]={"Super Potion",50},[21]={"Hyper Potion",200},[20]={"Max Potion",999},[19]={"Full Restore",999},[23]={"Full Heal",0}}
local ask,items,armed,delay,down = nil,{},false,0,{}
local orders,done,turn = nil,{},0
local EXEC,COMM = 0x02023BC8,0x02023E82   -- gBattleControllerExecFlags, gBattleCommunication
local HOLD = 0xA0              -- spare exec bits for enemy battlers 1 and 3: they stall the turn, not the game
local turn_open,since,told = false,nil,false
local BUFFER_B = 0x020233C4
local HEAL_ITEMS = {[13]=2,[20]=2,[21]=2,[22]=2,[26]=2,[27]=2,[28]=2,[29]=2,[30]=2,[31]=2,[44]=2,[139]=2,[142]=2,[19]=1}
local team = nil                -- the exact Pokemon P2 sent for this battle
local picked = {}  -- replacements already promised to a fainted slot
local function mon_b(b) return MONS+b*0x58 end
local function slot_of(b)                            -- enemy party slot of an active battler
  local pid=r32(mon_b(b)+0x48)
  for i=0,5 do if pid~=0 and r32(ENEMY+i*100)==pid then return i end end
end
local function name_of(a) local d,sp=info(a); return d and text(0x08245EE0+OFF+sp*11,10) or "?" end
local function foe_ids() return r32(FLAGS)&1~=0 and {1,3} or {1} end
local function bench()
  local active,t={},{}
  for _,b in ipairs(foe_ids()) do if r16(mon_b(b)+0x28)>0 then active[slot_of(b) or -1]=true end end
  for i=0,5 do
    local a=ENEMY+i*100
    if r32(a)~=0 and r16(a+0x56)>0 and not active[i] and not picked[i] then t[#t+1]=string.format('[%d,"%s",%d]',i,name_of(a),r16(a+0x56)) end
  end
  return t
end
local function ask_json()
  if not ask then return "null" end
  local foes={}
  for _,b in ipairs(ask.who) do
    local m={}
    if ask.kind=="turn" then
      for k=0,3 do
        local id,pp=r16(mon_b(b)+12+k*2),r8(mon_b(b)+36+k)
        if id>0 and id<355 and pp>0 then m[#m+1]=string.format('[%d,"%s",%d,%d]',k,text(0x08247094+OFF+id*13,13),pp,r8(0x08250C04+OFF+id*12+2)%18) end
      end
    end
    local i=slot_of(b)
    foes[#foes+1]=string.format('{"b":%d,"name":"%s","moves":[%s]}',b,i and name_of(ENEMY+i*100) or "?",table.concat(m,","))
  end
  local it={}
  for k,id in pairs(items) do if HEAL[id] then it[#it+1]=string.format('[%d,"%s"]',k,HEAL[id][1]) end end
  local targets={}
  for _,b in ipairs({0,2}) do
    if (b==0 or r32(FLAGS)&1~=0) and r16(mon_b(b)+0x28)>0 then targets[#targets+1]=string.format('[%d,"%s"]',b,text(0x08245EE0+OFF+r16(mon_b(b))*11,10)) end
  end
  return string.format('{"turn":%d,"p1ready":%s,"targets":[%s],"kind":"%s","double":%s,"foes":[%s],"bench":[%s],"items":[%s]}',
    turn,tostring(done[0]==true),table.concat(targets,","),ask.kind,tostring(r32(FLAGS)&1~=0),table.concat(foes,","),table.concat(bench(),","),table.concat(it,","))
end
local sent={}                    -- uid -> checksum of data already given to the hub
local function side(list)            -- what is on the field, for the battle window
  local t={}
  for _,b in ipairs(list) do
    local m=mon_b(b)
    if (b<2 or r32(FLAGS)&1~=0) and r16(m)>0 and r16(m)<412 and r16(m+0x28)>0 then
      t[#t+1]=string.format('{"b":%d,"name":"%s","level":%d,"hp":%d,"max":%d}',b,text(0x08245EE0+OFF+r16(m)*11,10),r8(m+0x2A),r16(m+0x28),r16(m+0x2C))
    end
  end
  return table.concat(t,",")
end
local event,seq,lastpp = "",0,{}
local function watch()                -- a PP drop means that battler just used that move
  for b=0,(r32(FLAGS)&1~=0 and 3 or 1) do
    local m=mon_b(b); local pid=r32(m+0x48)
    for k=0,3 do
      local pp,id,old=r8(m+36+k),r16(m+12+k*2),lastpp[b*4+k]
      if old and old[1]==pid and old[2]==id and pp<old[3] and id>0 and id<355 then
        local t=r8(0x02023D6C)
        if t>3 or t%2==b%2 then t=b~1 end
        seq=seq+1
        event=string.format(',"event":{"n":%d,"user":%d,"target":%d,"name":"%s","move":"%s"}',
          seq,b,t,text(0x08245EE0+OFF+r16(m)*11,10),text(0x08247094+OFF+id*13,13))
        lastpp[b*4+k]={pid,id,pp}; return true
      end
      lastpp[b*4+k]={pid,id,pp}
    end
  end
end
local function move_list(a)
  local t={}
  for _,m in ipairs(moves_of(a)) do t[#t+1]=m[2] end
  return table.concat(t,",")
end
local BADGES = 0x0EE0+0x104                          -- save block 1: flags 0x820-0x827, one bit per badge
local function flag(sb,n) return r8(sb+0x0EE0+(n>>3))&(1<<(n&7))~=0 end
local OAK_IDS = {511,512,513}                        -- the trainer slots the post-game Oak fight uses
local function progress(sb)                          -- 0 before the Champion ... 4 when the run is finished
  if PLAYER~=1 then return stage end                 -- P2 follows what P1 reports
  if not flag(sb,0x82C) then return 0 end            -- FLAG_SYS_GAME_CLEAR: Champion beaten
  if not flag(sb,0x846) then return 1 end            -- FLAG_SYS_SEVII_MAP_4567: Rainbow Pass, islands 4-7 open
  if not flag(sb,0x844) then return 2 end            -- FLAG_SYS_CAN_LINK_WITH_RS: Hoenn link (opens Cerulean Cave)
  if text(0x0823EAC8+OFF+511*40+4,12)=="OAK" then   -- this ROM has the Oak fight: it is the last boss
    for _,id in ipairs(OAK_IDS) do if flag(sb,0x500+id) then return 4 end end
    return 3
  end
  return 4
end
-- P1 flags that P2's game is given too, because a battle P2 never fights sets them.
-- Sent as extra bits of "story": Game Corner grunt, Celadon Rockets, Tower grunts (3), Saffron Rockets, Sapphire, Ruby
local MIRROR = {0x05B,0x05F,0x05E,0x083,0x084,0x03E,0x2DC,0x2DD}
local function save_block()
  local s=r32(0x03005008)
  if s>=0x02000000 and s<0x02040000 then return s end
end
local function report()
  local mons,extra={},""
  if PLAYER==2 then
    local raws={}
    each_mon(function(a,where)
      local u,sum=uid(a),r32(a+28)
      if #raws<30 and sent[u]~=sum then
        local h=party_hex(a)
        if h then raws[#raws+1]='"'..u..'":"'..h..'"'; sent[u]=sum end
      end
      local d,sp,base,lv=info(a)
      if d then mons[#mons+1]=string.format('["%s","%s",%d,%d,%d,"%s","%s",%d,"%s"]',uid(a),name_of(a),lv,r8(base+6),r8(base+7),where,move_list(a),d("G",0)>>16,text(0x083DB028+OFF+(d("G",0)>>16)*44,14)) end
    end)
    if #raws>0 then send('{"player":2,"raw":{'..table.concat(raws,",")..'}}\n') end
  end
  local hp={}
  for i=0,math.min(r8(PCOUNT),6)-1 do hp[#hp+1]=string.format('["%s",%d]',uid(PARTY+i*100),r16(PARTY+i*100+0x56)) end
  if PLAYER==1 and age>0 then
    local t=0x0823EAC8+OFF+r16(OPP)*40
    local foes={}
    for i=0,5 do local a=ENEMY+i*100; if r32(a)~=0 then foes[#foes+1]=string.format('["%s",%d]',uid(a),r16(a+0x56)) end end
    local mine,theirs="",""             -- battle data is stale until the intro has loaded it
    if age>90 then mine,theirs=side({0,2}),side({1,3}) end
    extra=string.format(',"mine":[%s],"theirs":[%s]',mine,theirs)..event..string.format(',"class":"%s","trainer":"%s","size":%d,"double":%s,"foes":[%s],"ask":%s',
      text(0x0823E558+OFF+r8(t+1)*13,13), text(t+4,12), r8(t+32), tostring(r32(FLAGS)&1~=0), table.concat(foes,","), ask_json())
  end
  local sb=save_block()
  if PLAYER==1 and sb and r8(PCOUNT)>0 then
    local ids={}
    for _,p in ipairs({{0x3B8,30},{0x464,58}}) do
      for i=0,p[2]-1 do
        local id=r16(sb+p[1]+i*4)
        if id>0 and (p[1]==0x3B8 or (id>=339 and id<=346)) then ids[#ids+1]=id end
      end
    end
    local story=((r8(sb+0x0EE0+0x46)&0x10~=0) and 1 or 0) + (r16(sb+0x1000+0x62*2)==1 and 2 or 0)
      + (flag(sb,0x829) and 4 or 0)                     -- 4 = P1 has the Pokedex (P2 gets it too)
    for i,f in ipairs(MIRROR) do if flag(sb,f) then story=story|(1<<(i+2)) end end
    extra=extra..string.format(',"badges":%d,"keys":[%s],"story":%d',r8(sb+BADGES),table.concat(ids,","),story)
    extra=extra..',"champ":'..tostring(r8(sb+0x0EE0+0x105)&0x10~=0)..',"stage":'..progress(sb)
  end
  send(string.format('{"player":%d,"battle":%s,"party":[%s],"mons":[%s]%s}\n',
    PLAYER, tostring(age>0), table.concat(hp,","), table.concat(mons,","), extra))
end
-- The active Pokemon uses the game's own Trainer item turn, with its message and HP bar.
local XSTAT={[74]=0x80,[75]=0x01,[76]=0x02,[77]=0x04,[78]=0x20,[79]=0x08}   -- Dire Hit and X items
local function set_pp(b,slot,packed)                 -- Ether, Elixir, Leppa: copy P2's result across
  local a=ENEMY+slot*100
  local pid=r32(a); local key=pid~r32(a+4)
  local at=a+32+(PERMS[pid%24+1]:find("A")-1)*12+8
  local old=r32(at)~key
  emu:write32(at,packed~key)
  emu:write16(a+28,(r16(a+28)+(packed&0xFFFF)+(packed>>16)-(old&0xFFFF)-(old>>16))&0xFFFF)
  if slot_of(b)==slot then
    for k=0,3 do emu:write8(mon_b(b)+36+k,(packed>>(k*8))&255) end
  end
  emu:write8(ACTION+b,13)                             -- the item costs the turn
end
local function trainer_item(b,v,status,item)
  if slot_of(b)~=v or r16(mon_b(b)+0x28)==0 then return false end
  local kind,flags=HEAL_ITEMS[item],0
  if XSTAT[item] then kind,flags=4,XSTAT[item] elseif item==73 then kind=5 end   -- 73 = Guard Spec
  if not kind then                                   -- status cure: flag says which message to print
    local cured=r32(ENEMY+v*100+0x50)&~status
    flags=cured&7~=0 and 0x20 or cured&0x88~=0 and 0x10 or cured&0x10~=0 and 8
      or cured&0x20~=0 and 4 or cured&0x40~=0 and 2 or 0
    if flags==0 then return false end
    kind=3
  end
  local bs=r32(BSTRUCT)
  emu:write8(bs+0xC4+(b>>1),kind); emu:write8(bs+0xC6+(b>>1),flags)
  emu:write8(BUFFER_B+b*0x200+1,item&255); emu:write8(BUFFER_B+b*0x200+2,item>>8)
  emu:write8(ACTION+b,1)
  return true
end
-- order = "battler:kind:value:target"  (kind m=move, s=switch, i=item)
local function apply(b,kind,v,target,status,item)
  local bs=r32(BSTRUCT)
  if ask.kind=="switch" then
    if kind=="s" then emu:write8(bs+0x92+(b>>1),v); picked[v]=true end
  elseif kind=="m" then
    local id=r16(mon_b(b)+12+v*2)
    local self_=r8(0x08250C04+OFF+id*12+6)&0x12~=0
    emu:write8(ACTION+b,0); emu:write8(bs+0x80+b,v); emu:write16(CHOSEN+b*2,id)
    emu:write8(bs+0x0C+b, self_ and b or target)
  elseif kind=="s" then
    emu:write8(ACTION+b,2); emu:write8(bs+0x5C+b,v)
  elseif kind=="i" then                              -- P2's item: target = new HP of party slot v
    if item and ((item>=34 and item<=37) or item==138) then return set_pp(b,v,status) end
    if item and trainer_item(b,v,status,item) then return end
    local a=ENEMY+v*100
    emu:write16(a+0x56,target); emu:write32(a+0x50,status)
    for _,f in ipairs(foe_ids()) do
      if r32(mon_b(f)+0x48)==r32(a) then emu:write16(mon_b(f)+0x28,target); emu:write32(mon_b(f)+0x4C,status) end
    end
    emu:write8(ACTION+b,13)                          -- the item costs the turn
  end
end
local pend={}                       -- uid -> held item after P1's battle
local function set_item(a,item)
  local key=r32(a)~r32(a+4)
  local at=a+32+(PERMS[r32(a)%24+1]:find("G")-1)*12
  local old=r32(at)~key
  emu:write32(at,((old&0xFFFF)|(item<<16))~key)
  emu:write16(a+28,(r16(a+28)+item-(old>>16))&0xFFFF)
end
---------------------------------------------------------------- badges and level cap
local CAPS = {[0]=14,21,24,29,43,43,47,50,63}        -- next leader's ace; 63 = the League
local POST = {[1]=65,[2]=70,[3]=75}                   -- Champion; Rainbow Pass; Hoenn link (Oak's ace)
local within={}                                      -- Pokemon seen at or under the cap
local function share_badges(sb)                      -- P2 gets every badge P1 earns
  if not p1_badges then return end
  local have=r8(sb+BADGES)
  if have|p1_badges~=have then emu:write8(sb+BADGES,have|p1_badges) end
end
local function set_cap(badges,sb)
  local n=0
  while n<8 and badges&(1<<n)~=0 do n=n+1 end
  local st=progress(sb)
  if champ and st<1 then st=1 end                    -- an older hub only says the Champion is beaten
  local want=st>=4 and 100 or POST[st] or CAPS[n]    -- 100 = no cap
  if want~=cap then
    cap,sent=want,{}                                 -- resend P2's Pokemon with the new cap
    console:log(want==100 and "Trainer Master: no level cap" or "Trainer Master: level cap is "..cap)
  end
end
local function set_exp(a,exp)
  local key=r32(a)~r32(a+4)
  local at=a+32+(PERMS[r32(a)%24+1]:find("G")-1)*12+4
  local old=r32(at)~key
  emu:write32(at,exp~key)
  emu:write16(a+28,(r16(a+28)+(exp&0xFFFF)+(exp>>16)-(old&0xFFFF)-(old>>16))&0xFFFF)
end
local function set_level(a,d,sp,base,lv)             -- party Pokemon: level and stats
  local stats=stats_of(a,d,sp,base,lv)
  local old_max,hp = r16(a+0x58),r16(a+0x56)
  emu:write8(a+0x54,lv)
  for k,v in ipairs(stats) do emu:write16(a+0x58+(k-1)*2,v) end
  if hp>0 then emu:write16(a+0x56,math.max(1,hp+stats[1]-old_max)) end
end
local function enforce_cap()                         -- party only, outside battle
  for i=0,math.min(r8(PCOUNT),6)-1 do
    local a=PARTY+i*100
    local d,sp,base=info(a)
    if d then
      local u,level = uid(a),r8(a+0x54)
      if level<=cap then within[u]=true end
      local limit=r32(0x08253AE4+OFF+r8(base+19)*404+cap*4)
      if within[u] and d("G",1)>limit then
        set_exp(a,limit)
        if level>cap then set_level(a,d,sp,base,cap) end
      end
    end
  end
end
---------------------------------------------------------------- nothing gained at the cap
local function no_exp_at_cap()                       -- skip a capped Pokemon's turn in the exp routine
  if r8(0x02023FE0)~=2 then return end               -- gBattleScripting.getexpState
  local slot=r8(r32(BSTRUCT)+0x10)                   -- expGetterMonId
  if slot<6 and r32(PARTY+slot*100)~=0 and r8(PARTY+slot*100+0x54)>=cap then
    emu:write32(0x02023D50,0); emu:write8(0x02023FE0,5)
  end
end
local function block_candy()                         -- Rare Candy: "It won't have any effect"
  if r32(0x03005E98)~=(r8(0x080000BC)==0 and 0x081262AC or 0x08126324)+1 then return end
  local id,slot = r16(0x0203AD30),r8(0x0203B0A9)     -- selected item, party menu slot
  if slot>5 or (id~=68 and id~=1) then return end
  local a=PARTY+slot*100                             -- capped, or not the Super Rare Candy target
  local want=(r8(a+0x54)>=cap or (boost and uid(a)~=boost.u)) and 1 or 68
  if want~=id then emu:write16(0x0203AD30,want) end
end
---------------------------------------------------------------- bag and P2 rewards
local function pocket_add(sb,offset,size,id,top_up)  -- false if the pocket is full
  local key=r32(r32(0x0300500C)+0xF20)&0xFFFF
  local free
  for i=0,size-1 do
    local a=sb+offset+i*4
    if r16(a)==id then
      if top_up then emu:write16(a+2,((r16(a+2)~key)+1)~key) end
      return true
    end
    if r16(a)==0 and not free then free=a end
  end
  if free then emu:write16(free,id); emu:write16(free+2,1~key); return true end
  return false
end
local function candy_count(sb)
  local key=r32(r32(0x0300500C)+0xF20)&0xFFFF
  for i=0,41 do
    local a=sb+0x310+i*4
    if r16(a)==68 then return r16(a+2)~key, a end
  end
  return 0
end
local function set_candy(sb,n)                        -- false if there is no room for it
  if n>0 and not pocket_add(sb,0x310,42,68) then return false end
  local _,a=candy_count(sb)
  if a then
    local key=r32(r32(0x0300500C)+0xF20)&0xFFFF
    if n>0 then emu:write16(a+2,n~key) else emu:write16(a,0); emu:write16(a+2,key) end
  end
  return true
end
-- Super Rare Candy: bring the Pokemon to slot 1, use real Rare Candies on it for P2, then put it back
local function get(a,n) return emu:readRange(a,n) end
local function put(a,data) for i=1,#data do emu:write8(a+i-1,data:byte(i)) end end
local function slot(i) return PARTY+i*100 end
local function swap(i,j) local x,y=get(slot(i),100),get(slot(j),100); put(slot(i),y); put(slot(j),x) end
local function party_find(u)
  for i=0,math.min(r8(PCOUNT),6)-1 do if uid(slot(i))==u then return i end end
end
local function box_addr(n) return r32(STORAGE)+4+n*80 end
local function rom(rev0,rev1) return (r8(0x080000BC)==0 and rev0 or rev1)+1 end
local function bring_forward()
  local i=party_find(boost.u)
  if i then
    if i>0 then boost.first=uid(slot(0)); swap(0,i) end
    return true
  end
  for n=0,419 do
    local a=box_addr(n)
    if uid(a)==boost.u then
      local d,sp,base,lv=info(a); if not d then return end
      local count,mon=r8(PCOUNT),get(a,80)
      boost.box=n
      if count<6 then                                -- room: slot 1 waits at the end of the party
        boost.first=uid(slot(0)); put(slot(count),get(slot(0),100)); put(a,string.rep("\0",80))
        emu:write8(PCOUNT,count+1)
      else                                           -- full: slot 1 waits in the box slot
        local old=get(slot(0),100); boost.tail=old:sub(81); put(a,old:sub(1,80))
      end
      put(slot(0),mon..string.rep("\0",4)..string.char(lv,255)..string.rep("\0",14))
      set_level(slot(0),d,sp,base,lv)
      emu:write16(slot(0)+0x56,r16(slot(0)+0x58))
      return true
    end
  end
end
local function send_back()
  if boost.box then
    local a,mon = box_addr(boost.box),get(slot(0),80)
    if boost.tail then
      local old=get(a,80); put(a,mon); put(slot(0),old..boost.tail)
    else
      put(a,mon)
      local j,count = party_find(boost.first),r8(PCOUNT)
      if j then
        put(slot(0),get(slot(j),100))
        for k=j,count-2 do put(slot(k),get(slot(k+1),100)) end
        put(slot(count-1),string.rep("\0",100)); emu:write8(PCOUNT,count-1)
      end
    end
  elseif boost.first then
    local j=party_find(boost.first); if j then swap(0,j) end
  end
end
local function menu_waiting()                        -- "Use on which Pokemon?" is taking input
  for i=0,15 do
    local t=0x03005090+i*40
    if r8(t+4)==1 and r32(t)==rom(0x0811FB28,0x0811FBA0) then return true end
  end
end
local function drive_boost(sb)                       -- every frame while P2 is out of battle
  local walking = r32(0x030030F4)==rom(0x080565B4,0x080565C8)
  if boost.menu then
    -- The game would return to a bag that was never opened (black screen). Instead, reopen the
    -- party screen after each level until the cap, and otherwise return straight to the map.
    local lv=r8(slot(0)+0x54)
    if menu_waiting() and lv<cap then boost.at=lv; set_candy(sb,boost.own+1) end
    local bag,field = rom(0x08124D90,0x08124E08),rom(0x080567DC,0x080567F0)
    local again = rom(0x08124C8C,0x08124D04)
    local now = r32(0x0203B0A0)                       -- gPartyMenu.exitCallback
    if now==bag or now==field or now==again then
      emu:write32(0x0203B0A0,(lv>boost.at and lv<cap) and again or field)
    end
    -- Wait for the entire native Rare Candy flow to finish. In particular, do not
    -- queue another candy while the level-up, move-learning, or evolution text is open.
    -- The old fixed timeout could expire during those screens and start a second
    -- item-use sequence on top of the first one.
    local clear = walking and r8(0x03000F9C)==0
      and r8(0x02037078+3)~=1 and not menu_waiting()
    if clear then
      boost.menu_idle=(boost.menu_idle or 0)+1
      if boost.menu_idle>=20 then
        boost.menu,boost.menu_idle,boost.idle=nil,0,0
      end
    else
      boost.menu_idle=0
    end
    return
  end
  -- only when standing still with no dialog or menu open
  if not walking or r8(0x03000F9C)~=0 or r8(0x02037078+3)==1 then boost.idle=0; return end
  boost.idle=(boost.idle or 0)+1
  if boost.idle<45 then return end
  boost.idle=0
  if boost.own then set_candy(sb,boost.own) end       -- take back any unused Super Rare Candy
  if not boost.moved then
    local i,found=party_find(boost.u),nil
    if i then found=slot(i) else
      for n=0,419 do if uid(box_addr(n))==boost.u then found=box_addr(n) break end end
    end
    if not found then send('{"player":2,"refund":1,"why":"missing"}\n'); boost=nil; return end
    local d,sp,base,lv=info(found)
    if not d or lv>=cap then send('{"player":2,"refund":1}\n'); boost=nil; return end
    if not bring_forward() then return end
    boost.moved=true
  end
  if uid(slot(0))~=boost.u then                      -- P2 reordered the party between candies
    local i=party_find(boost.u); if not i then return end
    swap(0,i)
  end
  local d,sp,base,lv=info(slot(0)); if not d then return end
  if lv>=cap then
    send_back(); sent[boost.u]=nil                    -- send its new data before the hub can use it
    send('{"player":2,"boost_done":1}\n'); boost=nil; return
  end
  -- Do not edit EXP or level directly here. A real Rare Candy raises exactly
  -- one level and lets the game run its normal move-learning/evolution routines.
  boost.own=boost.own or candy_count(sb)              -- P2's own Rare Candies are kept
  if not set_candy(sb,boost.own+1) then
    send_back(); send('{"player":2,"refund":1,"why":"bag"}\n'); boost=nil; return
  end
  boost.at=lv
  emu:write16(0x0203AD30,68); emu:write8(0x0203B0A9,0)
  emu:write32(0x03005E98,rom(0x081262AC,0x08126324))     -- gItemUseCB = Rare Candy
  emu:write8(0x030030F0+0x438,0)
  emu:write32(0x030030F4,rom(0x08124C8C,0x08124D04))     -- open the party menu to use it
  boost.menu,boost.menu_idle=0,0
end
local function share_keys(sb)                        -- P2 gets P1's key items, HMs and ticket
  for _,id in ipairs(keys.items) do
    if id>=339 and id<=346 then pocket_add(sb,0x464,58,id) elseif id~=349 and id~=357 and id~=358 then pocket_add(sb,0x3B8,30,id) end   -- P2 picks their own fossil
  end
  if keys.story&1~=0 then emu:write8(sb+0x0EE0+0x46,r8(sb+0x0EE0+0x46)|0x10) end   -- S.S. Ticket flag
  if keys.story&2~=0 then emu:write16(sb+0x1000+0x62*2,1) end                      -- Saffron guards
end
-- Oak's Parcel / Pokedex. The game's own scene (Viridian Mart parcel -> Oak's lab) works for P2, but only
-- while the story flags this script forces on P2 are held back until P2 really has the Pokedex.
local DEX_GET,GAME_CLEAR = 0x829,0x82C                  -- FLAG_SYS_POKEDEX_GET, FLAG_SYS_GAME_CLEAR
local PARCEL = 349                                      -- ITEM_OAKS_PARCEL
local function set_flag(sb,n,on)
  local a,m=sb+0x0EE0+(n>>3),1<<(n&7)
  emu:write8(a,on and (r8(a)|m) or (r8(a)&~m&0xFF))
end
local function var_at(sb,v) return sb+0x1000+(v-0x4000)*2 end
local function remove_parcel(sb)                        -- take Oak's Parcel out of the Key Items pocket
  local key=r32(r32(0x0300500C)+0xF20)&0xFFFF
  for i=0,29 do
    local a=sb+0x3B8+i*4
    if r16(a)==PARCEL then emu:write16(a,0); emu:write16(a+2,key); return true end
  end
end
local function add_qty(sb,offset,size,id,n)            -- add n of an item to a bag pocket
  local key=r32(r32(0x0300500C)+0xF20)&0xFFFF
  local free
  for i=0,size-1 do
    local a=sb+offset+i*4
    if r16(a)==id then emu:write16(a+2,math.min(999,(r16(a+2)~key)+n)~key); return end
    if r16(a)==0 and not free then free=a end
  end
  if free then emu:write16(free,id); emu:write16(free+2,n~key) end
end
local function grant_dex(sb)                            -- everything Oak's Pokedex scene gives, minus the cutscene
  emu:write32(r32(0x0300500C)+0xA8,r32(r32(0x0300500C)+0xA8)|0x31)   -- SetUnlockedPokedexFlags (gcnLinkFlags bits 0, 4, 5)
  set_flag(sb,DEX_GET,true)
  set_flag(sb,0x03A,true)                              -- FLAG_HIDE_POKEDEX: the two Pokedexes leave Oak's desk
  set_flag(sb,0x02D,true)                              -- FLAG_HIDE_RIVAL_IN_LAB: the rival has left
  remove_parcel(sb)
  for v,to in pairs({[0x4057]=2,[0x4055]=6,[0x4051]=1,[0x4058]=1,[0x4054]=1,[0x407C]=1}) do
    local a=var_at(sb,v)
    if r16(a)<to then emu:write16(a,to) end
  end
  add_qty(sb,0x430,13,4,5)                             -- Oak's 5 Poke Balls
  console:log("Trainer Master: P1 has the Pokedex, so Player 2 got it too")
end
local function story_sync(sb)                           -- P2 only, out of battle
  for i,f in ipairs(MIRROR) do
    -- the Sapphire waits until P2's Celio is asking for it (scene 5)
    if keys and keys.story&(1<<(i+2))~=0 and not flag(sb,f)
       and (f~=0x2DC or r16(var_at(sb,0x4076))==5)
       and (f~=0x2DD or r16(var_at(sb,0x4076))==4) then   -- the Ruby: when Celio wants it (scene 4)
      set_flag(sb,f,true)
      if f==0x2DD then set_flag(sb,0x08A,true) end       -- no Ruby left lying at Mt. Ember
      if f==0x03E then set_flag(sb,0x03F,false) end      -- Saffron's townspeople come back
      if f==0x2DC then set_flag(sb,0x2D5,true); set_flag(sb,0x088,true) end  -- warehouse cleared
    end
  end
  -- Mt. Moon: skip Super Nerd Miguel's ambush. P2 already counts him as beaten, so the fossils are free.
  if r16(var_at(sb,0x408B))==0 then emu:write16(var_at(sb,0x408B),1) end   -- VAR_MAP_SCENE_MT_MOON_B2F
  -- Blaine's script is what brings Bill to Cinnabar. Not while P2 is on that map: he loads on entry.
  if r8(sb+BADGES)&0x40~=0 and r16(var_at(sb,0x4071))==0 and not (r8(sb+4)==3 and r8(sb+5)==8) then
    emu:write16(var_at(sb,0x4071),1)                     -- VAR_MAP_SCENE_CINNABAR_ISLAND
    set_flag(sb,0x062,false)                             -- show Bill
  end
end
local function parcel_sync(sb)                          -- P2 only, out of battle
  -- Brock's script is what retires the Pewter guide, and P2 never runs it
  if r8(sb+BADGES)&1~=0 and r16(var_at(sb,0x406C))==0 then
    emu:write16(var_at(sb,0x406C),1)                     -- VAR_MAP_SCENE_PEWTER_CITY
    set_flag(sb,0x02E,true)                              -- hide the gym guide
    set_flag(sb,0x092,false)                             -- show the Running Shoes aide
  end
  if not flag(sb,DEX_GET) and keys and keys.story&4~=0
     and not (r8(sb+4)==4 and r8(sb+5)==3) then          -- not while P2 is inside Oak's lab: let that scene finish
    grant_dex(sb); return
  end
  if not flag(sb,DEX_GET) then
    -- No Pokedex yet: Oak must still run the parcel scene. Undo anything that would skip it.
    if r16(var_at(sb,0x4052))==1 then emu:write16(var_at(sb,0x4052),0) end   -- Cerulean rival var: Oak would just "rate" a Pokedex
    if flag(sb,GAME_CLEAR) then set_flag(sb,GAME_CLEAR,false) end            -- Oak would jump to the National Dex scene
    return
  end
  -- P2 has the Pokedex (their own delivery, or any other way): the parcel is delivered for good.
  remove_parcel(sb)
  local mart,lab=var_at(sb,0x4057),var_at(sb,0x4055)
  if r16(mart)<2 then emu:write16(mart,2) end                                -- Viridian Mart: parcel delivered
  if r16(lab)<6 then emu:write16(lab,6) end                                  -- Oak's lab: Pokedex scene finished
end
local function pay(sb)
  if money_due>0 then
    local key=r32(r32(0x0300500C)+0xF20)
    local total=math.min(999999,(r32(sb+0x290)~key)+money_due)
    emu:write32(sb+0x290,total~key)
    console:log("Trainer Master: you got "..money_due.." for knocking out P1's Pokemon"); money_due=0
  end
end
local function count_kos()                           -- P1: report each of their Pokemon that faints
  for i=0,math.min(r8(PCOUNT),6)-1 do
    local a=PARTY+i*100
    local u=uid(a)
    if r16(a+0x56)>0 then alive[u]=true
    elseif alive[u] then
      alive[u]=nil
      local class,value = r8(0x0823EAC8+OFF+r16(OPP)*40+1),5
      for k=0,104 do                                 -- the game's prize money table
        local e=0x0824F220+OFF+k*4
        if r8(e)==class then value=r8(e+1) end
        if r8(e)==class or r8(e)==0xFF then break end
      end
      send(string.format('{"player":1,"ko":%d}\n',4*r8(a+0x54)*value))
    end
  end
end
---------------------------------------------------------------- death boxes (boxes 12-14, by number)
local GRAVE,SLOTS = 11*30,14*30                      -- first death box slot, total box slots
local fallen,deads,whited,calm,over = {},{},false,0,false
local function is_dead(u) return fallen[u] or deads[u] end
local function is_egg(d) return (d("M",1)>>30)&1==1 end
local function filled(a) return r32(a)~=0 or r32(a+4)~=0 end
local function name_death_boxes(s)                   -- only default names, so renames are kept
  for i=1,3 do
    local a=s+0x8344+(10+i)*9
    local raw=emu:readRange(a,9):match("^[^\255]*"):gsub("%z","")
    if raw==string.char(188,201,210,162,162+i) then  -- "BOX12" to "BOX14"
      put(a,string.char(190,191,187,206,194,0,161+i,255))     -- "DEATH 1" to "DEATH 3"
    end
  end
end
local function bury(a)                               -- move to the first open death box slot
  for n=GRAVE,SLOTS-1 do
    local to=box_addr(n)
    if not filled(to) then put(to,get(a,80)); return true end
  end
  console:log("Trainer Master: the death boxes are full")
end
local function best_reserve()                        -- highest level living Pokemon in boxes 1-11
  local best,top
  for n=0,GRAVE-1 do
    local a=box_addr(n)
    if filled(a) and not is_dead(uid(a)) then
      local d,_,_,lv=info(a)
      if d and not is_egg(d) and (not top or lv>top) then best,top=a,lv end
    end
  end
  return best
end
local function death_boxes()                         -- every frame, outside the mirrored battle
  local s=r32(STORAGE)
  if s<0x02000000 or s>=0x02038000 then return end
  local count=math.min(r8(PCOUNT),6)
  for i=0,count-1 do                                 -- remember deaths before a blackout heals them
    local a=slot(i)
    if filled(a) and r16(a+0x56)==0 then
      local u=uid(a)
      if not fallen[u] and info(a) then
        fallen[u]=true; send('{"player":'..PLAYER..',"buried":["'..u..'"]}\n')
      end
    end
  end
  local cb=r32(0x030030F4)
  if cb==rom(0x080566A4,0x080566B8) then whited=true end     -- the game is blacking out by itself
  local still = r8(INBATTLE)&2==0 and cb==rom(0x080565B4,0x080565C8) and r8(0x03000F9C)==0 and not boost
  calm = still and calm+1 or 0
  if calm<20 then return end
  if calm==20 then name_death_boxes(s) end
  if calm%60==20 then                                -- dead Pokemon sitting in ordinary boxes
    for n=0,GRAVE-1 do
      local a=box_addr(n)
      if filled(a) and is_dead(uid(a)) and bury(a) then put(a,string.rep("\0",80)) end
    end
  end
  local keep,gone,living = {},{},false
  for i=0,count-1 do
    local a=slot(i)
    local d=info(a)
    if d and is_dead(uid(a)) then gone[#gone+1]=get(a,100)
    else
      keep[#keep+1]=get(a,100)
      if d and not is_egg(d) then living=true end
    end
  end
  if #gone==0 then whited,over=false,false; return end
  local wipe,reserve = not living,nil
  if wipe then
    reserve=best_reserve()
    if not reserve then                              -- an empty party would break the game
      if not over then over=true; console:log("Trainer Master: no living Pokemon left, the run is over") end
      return
    end
  end
  for _,mon in ipairs(gone) do
    put(slot(0),mon)                                 -- bury() copies from memory
    if not bury(slot(0)) then keep[#keep+1]=mon end
  end
  for i=0,5 do put(slot(i),keep[i+1] or string.rep("\0",100)) end
  local total=#keep
  if reserve and total<6 then
    local a,d,sp,base,lv = slot(total),info(reserve)
    put(a,get(reserve,80)..string.rep("\0",4)..string.char(lv,255)..string.rep("\0",14))
    set_level(a,d,sp,base,lv)
    emu:write16(a+0x56,r16(a+0x58))
    put(reserve,string.rep("\0",80))
    total=total+1
  end
  emu:write8(PCOUNT,total)
  if wipe and not whited then                        -- wiped outside a battle (PvP): black out now
    emu:write32(0x030030F0,0); emu:write8(0x030030F0+0x438,0)
    emu:write32(0x030030F4,rom(0x080566A4,0x080566B8))
  end
  whited,calm = false,0
end
---------------------------------------------------------------- gym gifts (one Pokemon per leader, once)
-- trainer id -> unused save flag (FLAG_0x0AF to FLAG_0x0B8) that records P2 has that leader's gift
local LEADERS = {[414]=0xAF,[415]=0xB0,[416]=0xB1,[417]=0xB2,[418]=0xB3,[420]=0xB4,[419]=0xB5,[350]=0xB6,
  [348]=0xB7,[349]=0xB8}                             -- Giovanni: Rocket Hideout, Silph Co.
local gifts = {}                                     -- P2: trainer id -> 80-byte box Pokemon, from the hub
local function offer_gift()                          -- P1: call before P2's team replaces the leader's
  local id=r16(OPP)
  if not LEADERS[id] then return end
  local team_={}
  for i=0,5 do local a=ENEMY+i*100; if filled(a) and info(a) then team_[#team_+1]=a end end
  if #team_==0 then return end
  local a,t=team_[math.random(#team_)],{}
  for i=0,79 do t[#t+1]=string.format("%02x",r8(a+i)) end
  send(string.format('{"player":1,"gift":{"leader":%d,"mon":"%s"}}\n',id,table.concat(t)))
end
local function trainer_id(sb2)                       -- at an odd offset: one 32-bit read would scramble it
  return r16(sb2+0x0A)|(r16(sb2+0x0C)<<16)
end
local function make_own(mon)                         -- give it P2's OT name and ID, so it isn't "traded"
  local sb2=r32(0x0300500C)
  local pid,old=string.unpack("<I4I4",mon)
  local new=trainer_id(sb2)
  local t={}
  for i=0,11 do t[#t+1]=string.pack("<I4",string.unpack("<I4",mon,33+i*4)~(pid~old)~(pid~new)) end
  return mon:sub(1,4)..string.pack("<I4",new)..mon:sub(9,20)..emu:readRange(sb2,7)..mon:sub(28,32)..table.concat(t)
end
local function repair_gifts()                        -- gifts delivered earlier with a wrong ID looked traded
  local sb2,pids=r32(0x0300500C),{}
  for _,mon in pairs(gifts) do pids[string.unpack("<I4",mon)]=true end
  local id,name=trainer_id(sb2),emu:readRange(sb2,7):match("^[^\255]*")
  each_mon(function(a)
    local ot=r32(a+4)
    if pids[r32(a)] and ot~=id and ot&0xFFFF==id&0xFFFF and emu:readRange(a+20,7):match("^[^\255]*")==name
       and not is_dead(uid(a)) then
      put(a,make_own(emu:readRange(a,80)))
      console:log("Trainer Master: fixed a gift Pokemon's trainer ID")
    end
  end)
end
local function give_gifts(sb)                        -- P2: first empty slot in boxes 1-11
  local s=r32(STORAGE)
  if s<0x02000000 or s>=0x02038000 then return end
  repair_gifts()
  for id,mon in pairs(gifts) do
    if not flag(sb,LEADERS[id]) then
      for n=0,GRAVE-1 do
        local a=box_addr(n)
        if not filled(a) then
          put(a,make_own(mon)); set_flag(sb,LEADERS[id],true)
          console:log("Trainer Master: "..name_of(a).." from a boss's team is in Box "..(n//30+1))
          break
        end
      end
    end
  end
end
---------------------------------------------------------------- summary screen data for the hub
local CHARS = {[0]=" ",[0x1B]="é",[0xAB]="!",[0xAC]="?",[0xAD]=".",[0xAE]="-",[0xB0]="…",[0xB1]="“",[0xB2]="”",
  [0xB3]="‘",[0xB4]="’",[0xB5]="♂",[0xB6]="♀",[0xB8]=",",[0xBA]="/",[0xF0]=":",[0x53]="PK",[0x54]="MN",
  [0xFA]=" ",[0xFB]=" ",[0xFE]=" "}
local function full(a,n)                             -- game text with digits and punctuation
  local t={}
  for i=0,n-1 do
    local c=r8(a+i); if c==0xFF then break end
    if c>=0xA1 and c<=0xAA then t[#t+1]=tostring(c-0xA1)
    elseif c>=0xBB and c<=0xD4 then t[#t+1]=string.char(c-0xBB+65)
    elseif c>=0xD5 and c<=0xEE then t[#t+1]=string.char(c-0xD5+97)
    else t[#t+1]=CHARS[c] or "" end
  end
  return table.concat(t)
end
local function detail(u)
  local a,inparty
  each_mon(function(m,where) if not a and uid(m)==u then a,inparty=m,where=="Party" end end)
  if not a then return end
  local d,sp,base,lv=info(a); if not d then return end
  local pid,ot=r32(a),r32(a+4)
  local stats,hp
  if inparty then
    stats={}
    for k=0,5 do stats[#stats+1]=r16(a+0x58+k*2) end
    hp=r16(a+0x56)
  else
    stats=stats_of(a,d,sp,base,lv); hp=stats[1]
  end
  local exp,table_=d("G",1),0x08253AE4+OFF+r8(base+19)*404
  local next_=lv<100 and math.max(0,r32(table_+(lv+1)*4)-exp) or 0
  local into=lv<100 and (exp-r32(table_+lv*4))/math.max(1,r32(table_+(lv+1)*4)-r32(table_+lv*4)) or 0
  local ability=r8(base+22+((d("M",1)>>31)&1))
  local ratio,gender=r8(base+16),""
  if ratio~=255 then gender=(ratio==254 or (ratio~=0 and (pid&255)<ratio)) and "♀" or "♂" end
  local shiny=((ot&0xFFFF)~(ot>>16)~(pid&0xFFFF)~(pid>>16))<8
  local meta=d("M",0)
  local place,where=(meta>>8)&255,""
  if place>=88 and place<197 then where=full(r32(0x083F1CAC+OFF+(place-88)*4),30) end
  local item=d("G",0)>>16
  local moves={}
  local mdesc=r8(0x080000BC)==0 and 0x084886E8 or 0x08488748
  for k=0,3 do
    local id=(d("A",k//2)>>((k%2)*16))&0xFFFF
    if id>0 and id<355 then
      local bm=0x08250C04+OFF+id*12
      local max=r8(bm+4)+r8(bm+4)*((d("G",2)>>(k*2))&3)//5
      moves[#moves+1]=string.format('{"name":"%s","type":%d,"power":%d,"accuracy":%d,"pp":%d,"max":%d,"text":"%s"}',
        full(0x08247094+OFF+id*13,13),r8(bm+2),r8(bm+1),r8(bm+3),(d("A",2)>>(k*8))&255,max,full(r32(mdesc+(id-1)*4),120))
    end
  end
  return string.format('{"uid":"%s","species":"%s","nick":"%s","level":%d,"gender":"%s","shiny":%s,"dex":%d,"types":[%d,%d],',
      u,name_of(a),full(a+8,10),lv,gender,tostring(shiny),r16(0x08251FEE+OFF+(sp-1)*2),r8(base+6),r8(base+7))
    ..string.format('"ot":"%s","id":%d,"item":"%s","nature":%d,"met":%d,"place":"%s",',
      full(a+20,7),ot&0xFFFF,item>0 and full(0x083DB028+OFF+item*44,14) or "",pid%25,(meta>>16)&127,where)
    ..string.format('"hp":%d,"stats":[%s],"exp":%d,"next":%d,"into":%.3f,"ability":"%s","ability_text":"%s","moves":[%s]}',
      hp,table.concat(stats,","),exp,next_,into,full(0x0824FC40+OFF+ability*13,13),
      full(r32(0x0824FB08+OFF+ability*4),80),table.concat(moves,","))
end
local function command(line)
  local c,a=line:match("^(%u+) ?(.*)$")
  if c=="ASSIGN" then
    PLAYER=tonumber(a); console:log("Trainer Master: you are Player "..a)
  elseif c=="GET" then
    local want,got={},{}
    for u in a:gmatch("%x+") do want[#want+1]=u end
    each_mon(function(m) if not got[uid(m)] then got[uid(m)]=party_hex(m) end end)
    local out={}
    for _,u in ipairs(want) do if got[u] then out[#out+1]='"'..got[u]..'"' end end
    send('{"player":2,"team":['..table.concat(out,",")..']}\n')
  elseif c=="INFO" then
    send('{"player":2,"detail":'..(detail(a) or '{"uid":"'..a..'","missing":true}')..'}\n')
  elseif c=="TEAM" and ask and ask.kind=="team" then
    if a~="-" then
      local l={}; for x in a:gmatch("%x+") do l[#l+1]=x end
      team=l
      for i=0,5 do
        for j=0,99 do emu:write8(ENEMY+i*100+j, l[i+1] and tonumber(l[i+1]:sub(j*2+1,j*2+2),16) or 0) end
      end
    end
    hold=false
  elseif c=="ORDER" and ask and ask.kind~="team" then
    console:log("TM got order "..a)
    if ask.kind=="turn" then orders=a                 -- held back until P1 has chosen too
    else for b,k,v,t,x,n in a:gmatch("(%d):(%a):(%d+):(%d+):(%d+):?(%d*)") do apply(tonumber(b),k,tonumber(v),tonumber(t),tonumber(x),tonumber(n)) end end
    hold=false
  elseif c=="ITEM" then
    local u,n=a:match("^(%x+) (%d+)"); if u then pend[u]=tonumber(n) end
  elseif c=="FX" then puppet.receive(a)
  elseif c=="GIFT" then
    local id,h=a:match("^(%d+) (%x+)$")
    if id and #h==160 and LEADERS[tonumber(id)] then
      gifts[tonumber(id)]=h:gsub("%x%x",function(x) return string.char(tonumber(x,16)) end)
    end
  elseif c=="MONEY" then money_due=money_due+tonumber(a)
  elseif c=="DEADS" then
    deads={}; for u in a:gmatch("%S+") do deads[u]=true end
  elseif c=="CANDY" then
    if not boost or boost.u~=a then
      if r8(INBATTLE)&2~=0 then send('{"player":2,"refund":1,"why":"battle"}\n')   -- wild or PvP
      else boost={u=a} end
    end
  elseif c=="KEYS" then
    keys={items={}}
    for n in a:gmatch("%d+") do
      if keys.story then keys.items[#keys.items+1]=tonumber(n) else keys.story=tonumber(n) end
    end
  elseif c=="CHAMP" then champ=true
  elseif c=="STAGE" then stage=tonumber(a) or 0
  elseif c=="BADGES" then p1_badges=tonumber(a)
  elseif c=="DEAD" and age==0 then
    for i=0,math.min(r8(PCOUNT),6)-1 do
      if uid(PARTY+i*100)==a then emu:write16(PARTY+i*100+0x56,0) end
    end
  end
end
local function pump()
  while sock and sock:hasdata() do
    local d=sock:receive(4096)
    if not d then sock=nil return end
    buf=buf..d
    while true do
      local line,rest=buf:match("^([^\n]*)\n(.*)$")
      if not line then break end
      buf=rest; command(line)
    end
  end
end
local function pause(kind,who)                       -- freeze P1 until P2 answers
  ask,hold={kind=kind,who=who},true; report()
  if kind=="switch" then puppet.ask(send,kind,who,picked) end
  local start=os.time()
  while hold and sock and os.time()-start<(kind=="team" and 1800 or 180) do pump() end
  ask,hold=nil,false; report()
end
local function release_turn()
  emu:write32(EXEC,r32(EXEC)&~HOLD)
  turn_open,since,ask,orders,told=false,nil,nil,nil,false
end
local function hold_turn()            -- once the AI has chosen (state 4), stop the turn from starting
  -- only during move selection: message scripts (like "no running") wait for every exec bit to clear
  local selecting=r32(0x03004F84)==(r8(0x080000BC)==0 and 0x08014040 or 0x08014054)+1
  if not selecting then emu:write32(EXEC,r32(EXEC)&~HOLD); return false end
  local all=true
  for _,b in ipairs(foe_ids()) do
    if r16(mon_b(b)+0x28)>0 then
      if r8(COMM+b)==4 then emu:write32(EXEC,r32(EXEC)|(1<<(b+4))) else all=false end
    end
  end
  return all
end
local function keep_team()            -- nothing but P2's picks may sit in the enemy party
  if not team then return end
  for i=0,5 do
    local a,want=ENEMY+i*100,team[i+1]
    local have=string.format("%02x%02x%02x%02x",r8(a),r8(a+1),r8(a+2),r8(a+3))
    if want and have~=want:sub(1,8) then
      console:log(string.format("Trainer Master: restored slot %d (found %s)",i+1,have))
      for j=0,99 do emu:write8(a+j,tonumber(want:sub(j*2+1,j*2+2),16)) end
    elseif not want and have~="00000000" then
      console:log(string.format("Trainer Master: removed an extra Pokemon from slot %d (%s)",i+1,name_of(a)))
      for j=0,99 do emu:write8(a+j,0) end
    end
  end
  emu:write8(0x0202402A,#team)        -- gEnemyPartyCount
end
local stuck=0                        -- frames since P1 confirmed or the turn was released
local function state(label)          -- one line that shows where a frozen turn is sitting
  console:log(string.format("TM %s: main=%08x exec=%08x comm=%d,%d action=%d,%d orders=%s turn_open=%s",
    label, r32(0x03004F84), r32(EXEC), r8(COMM), r8(COMM+1), r8(ACTION), r8(ACTION+1), tostring(orders), tostring(turn_open)))
end
local here,settled,safe = nil,0,nil
local function league_rule()          -- P2 may not enter the Elite Four rooms; Victory Road is open
  local sb=r32(0x03005008)
  if sb<0x02000000 or sb>=0x02040000 or r8(INBATTLE)&2~=0 then return end
  if champ and flag(sb,DEX_GET) then set_flag(sb,GAME_CLEAR,true) end        -- game clear flag (after the Pokedex scene)
  local group,num=r8(sb+4),r8(sb+5)
  if group==1 and num>=75 and num<=80 then            -- Lorelei's room through Hall of Fame
    if safe then
      emu:loadStateBuffer(safe); here,settled=nil,0
      console:log("Trainer Master: Player 2 cannot challenge the Elite Four. Sent back.")
    end
    return
  end
  local map=group*256+num
  if map~=here then here,settled=map,0 end
  settled=settled+1
  if settled==30 then safe=emu:saveStateBuffer() end  -- remember the last place outside the League
end
callbacks:add("frame",function()
  OFF = OFF or r8(0x080000BC)*0x70
  frame=frame+1
  if not sock then
    PLAYER,sent,gifts=0,{},{}
    puppet.play(false)
    if turn_open then release_turn() end
    if frame%120==1 then sock=socket.connect("127.0.0.1",8766) end
    return
  end
  local fighting = r8(INBATTLE)&2~=0 and r32(FLAGS)&8~=0
  age = fighting and age+1 or 0
  if PLAYER==1 and age==0 and team then              -- send held items home
    local t={}
    for i=0,#team-1 do
      local a=ENEMY+i*100
      if r32(a)~=0 then t[#t+1]=string.format('["%s",%d]',uid(a),decode(a)("G",0)>>16) end
    end
    send('{"player":1,"held":['..table.concat(t,",")..']}\n')
  end
  if age==0 then alive={}; team=nil; event,lastpp='',{}; armed,delay,down,picked=false,0,{},{}; turn_open,since=false,nil end
  pump()
  if PLAYER==2 then
    if puppet.play(sock~=nil,send) then return end       -- in the mirrored battle: report nothing
    local save=r32(0x03005008)
    if P2_NO_TRAINERS and frame%300==0 and r8(INBATTLE)&2==0 and save>=0x02000000 and save<0x02040000 then
      for i=0,95 do emu:write8(save+0x0EE0+0xA0+i,0xFF) end
      local vars=save+0x1000                         -- rival scenes: Cerulean, S.S. Anne, Silph, Tower
      local has_dex=flag(save,DEX_GET)                -- 0x52 (Cerulean rival) would hijack Oak's talk before the Pokedex
      for _,v in ipairs({0x52,0x5B,0x5C,0x5D,0x6B}) do if v~=0x52 or has_dex then emu:write16(vars+v*2,1) end end
      local route22=r16(vars+0x54*2)                 -- both Route 22 rival fights
      if route22==1 or route22==3 then emu:write16(vars+0x54*2,route22+1) end
    end
  end
  if PLAYER==2 then league_rule() end
  if PLAYER==2 and next(pend) and r8(INBATTLE)&2==0 then
    each_mon(function(a) local u=uid(a); if pend[u] then set_item(a,pend[u]); pend[u]=nil end end)
  end
  local sb=save_block()
  if PLAYER>0 and sb and r8(PCOUNT)>0 then
    local earned = p1_badges                         -- a borrowed gym badge never raises the cap
    if PLAYER==1 then earned=r8(sb+BADGES) end
    if earned then set_cap(earned,sb) end
    if PLAYER==2 then share_badges(sb) end
    if cap and r8(INBATTLE)&2==0 and frame%30==0 then enforce_cap() end
  end
  if PLAYER==2 and sb and r8(PCOUNT)>0 and r8(INBATTLE)&2==0 then
    pay(sb)
    if frame%60==30 and r32(0x030030F4)==rom(0x080565B4,0x080565C8) and r8(0x03000F9C)==0 then give_gifts(sb) end
    if frame%30==0 then story_sync(sb); parcel_sync(sb) end
    if keys and frame%60==0 then share_keys(sb) end
    if boost and cap then drive_boost(sb) end
  end
  if PLAYER>0 and cap then
    if r8(INBATTLE)&2~=0 then no_exp_at_cap() else block_candy() end
  end
  if PLAYER>0 and sb and r8(PCOUNT)>0 then death_boxes() end
  if PLAYER==1 and age>90 and frame%10==0 then count_kos() end
  if PLAYER==1 then puppet.tidy(); puppet.record(send, age>90) end
  if PLAYER==1 and age>1 then keep_team() end
  if PLAYER==1 and age==1 then    -- swap the party BEFORE the game copies it into battle memory
    local t=0x0823EAC8+OFF+r16(OPP)*40
    items={}; for k=0,3 do local id=r16(t+16+k*2); if id>0 then items[k]=id end end
    offer_gift()
    pause("team",{})
  end
  if PLAYER==1 and age>90 then
    if r8(ACTION+1)==0xFF then armed,turn_open,delay,done,orders,since,told=true,true,0,{},nil,nil,false
    elseif armed then
      delay=delay+1
      if delay==30 then
        armed=false
        local who={}
        for _,b in ipairs(foe_ids()) do if r16(mon_b(b)+0x28)>0 then who[#who+1]=b end end
        turn=turn+1; ask={kind="turn",who=who}; report(); puppet.ask(send,"turn",who,{})   -- no freeze: both choose now
      end
    end
    for _,b in ipairs({0,2}) do
      local st=r8(COMM+b)                           -- 3/4 = confirmed
      if st==3 or st==4 then done[b]=true end
    end
    if turn_open then
      local held=hold_turn()                        -- works even if P1 mashes A before P2 has loaded
      local confirmed=done[0] and (r32(FLAGS)&1==0 or done[2])
      if confirmed and held and not orders and not told and r8(COMM)==4 then told=puppet.show_waiting() end
      if ask and ask.kind=="turn" and confirmed then
        since=since or os.time()
        if (orders and held) or os.time()-since>=180 then
          for b,k,v,t,x,n in (orders or ""):gmatch("(%d):(%a):(%d+):(%d+):(%d+):?(%d*)") do apply(tonumber(b),k,tonumber(v),tonumber(t),tonumber(x),tonumber(n)) end
          state("applying"); release_turn(); state("released"); stuck=1; report()
        end
      end
    end
    for _,b in ipairs(foe_ids()) do                 -- replacement after a faint
      local out=r16(mon_b(b)+0x28)==0
      if out and down[b]==false and #bench()>0 then down[b]=true; pause("switch",{b}) end
      down[b]=out
    end
    local all=true
    for _,b in ipairs(foe_ids()) do if r16(mon_b(b)+0x28)==0 then all=false end end
    if all then picked={} end
  end
  if PLAYER==1 and age>90 then
    if turn_open and done[0] then stuck=stuck+1 elseif stuck>0 then stuck=stuck+1 end
    if stuck>0 and stuck%300==0 and r8(COMM)>=3 then state("still waiting after "..stuck//60 .."s") end
    if r8(ACTION+1)==0xFF then stuck=0 end
  end
  if PLAYER==1 and age>90 and watch() then report() end
  if PLAYER>0 and frame%(PLAYER==2 and 90 or 15)==0 then report() end
end)
