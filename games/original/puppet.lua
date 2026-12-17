-- P1's game decides everything; P2's game acts it out. Addresses from pret/pokefirered symbols.
local M = {}
-- mGBA rejects emu, console and socket calls made inside a coroutine ("invalid context"),
-- so the menu coroutine hands each one back to the frame callback to run.
local co
local function main(f)
  if not (co and coroutine.running()==co) then return f() end
  local r=table.pack(coroutine.yield(f))
  if not r[1] then error(r[2],0) end
  return table.unpack(r,2,r.n)
end
local function hosted(name)
  return setmetatable({},{__index=function(_,method) return function(_,...)
    local a=table.pack(...)
    return main(function() local o=_ENV[name]; return o[method](o,table.unpack(a,1,a.n)) end)
  end end})
end
local emu,console = hosted("emu"),hosted("console")
local BUF,EXEC,MAIN,CTRL = 0x02022BC4,0x02023BC8,0x03004F84,0x03004FE0
local FLAGS,INDEX,MONS,ATK,TGT,EFF,ABSENT = 0x02022B4C,0x02023BCE,0x02023BE4,0x02023D6B,0x02023D6C,0x02023D6E,0x02023D70
local PARTY,ENEMY = 0x02024284,0x0202402C
local SHOW = {[4]=1,[5]=1,[6]=1,[10]=1,[13]=1,[15]=1,[16]=1,[24]=1,[26]=1,[27]=1,[41]=1,[43]=1,[44]=1,[45]=1,[51]=1,[52]=1}
local BUFB,MAINS,ORDER,SB1,SB2 = 0x020233C4,0x030030F0,0x0203B0DC,0x03005008,0x0300500C

---------------------------------------------------------------- P1: record
local live,last = false,{}
local function hex(s) return (s:gsub(".",function(c) return string.format("%02x",c:byte()) end)) end
local function log(m) console:log("TM puppet: "..m) end
local function packet(b)
  local t = {string.char(b,emu:read8(ATK),emu:read8(TGT),emu:read8(EFF),emu:read8(ABSENT),emu:read8(FLAGS)&1)}
  for _,r in ipairs({{INDEX,8},{BUF+b*0x200,80},{MONS,352},{PARTY,600},{ENEMY,600}}) do t[#t+1]=emu:readRange(r[1],r[2]) end
  return hex(table.concat(t))
end
local function own_or_local(d)    -- our "waiting" text and "no running from a Trainer" stay on P1
  return d:byte(1)==16 and (d:byte(2)==0x77 or d:byte(3)+d:byte(4)*256==225)
end
function M.record(send,fighting)                     -- call every frame on P1
  if not fighting then
    if live then send('{"player":1,"fx":"END"}\n') end
    live,last = false,{}
    return
  end
  local flags = emu:read32(EXEC)
  for b=0,(emu:read32(FLAGS)&1~=0 and 3 or 1) do
    local data = flags&(1<<b)~=0 and emu:readRange(BUF+b*0x200,80)
    if data and data~=last[b] then
      if not live and b==0 and data:byte(1)==18 then  -- first FIGHT menu: both Pokemon are out
        live=true; send('{"player":1,"fx":"START '..packet(b)..'"}\n'); log("sent START")
      elseif live and SHOW[data:byte(1)] and not own_or_local(data) then
        send('{"player":1,"fx":"EV '..packet(b)..'"}\n')
      end
    end
    last[b] = data or nil
  end
end

function M.ask(send,kind,who,blocked)                -- P1: ask P2 to choose in their own game
  if not live then                                   -- never drop a request: start P2's battle first
    live=true; send('{"player":1,"fx":"START '..packet(0)..'"}\n'); log("sent START late, from ASK")
  end
  local w,x=0,0
  for _,b in ipairs(who) do w=w|(1<<b) end
  for i in pairs(blocked) do x=x|(1<<i) end
  send('{"player":1,"fx":"ASK '..string.format("%02x%02x%02x",kind=="switch" and 1 or 0,w,x)..packet(who[1])..'"}\n')
  log("sent ASK ("..kind..")")
end

---------------------------------------------------------------- P2: replay
local queue,snap,ending,idle = {},nil,false,0
local skipfaint = {}   -- battlers whose fainted Pokemon the party menu already took off the field
local function write(a,s) for i=1,#s do emu:write8(a+i-1,s:byte(i)) end end
local function parse(h)                              -- unpack and swap sides
  local s = h:gsub("%x%x",function(x) return string.char(tonumber(x,16)) end)
  local at = 1
  local function take(n) local p=s:sub(at,at+n-1); at=at+n; return p end
  local head,idx,buf,mons,mine,theirs = take(6),take(8),take(80),take(352),take(600),take(600)
  local function pairs_(x,n) return x:sub(n+1,2*n)..x:sub(1,n)..x:sub(3*n+1,4*n)..x:sub(2*n+1,3*n) end
  local b = {buf:byte(1,80)}
  if b[1]==16 then                                   -- text: battler numbers inside the message
    b[12],b[15] = b[12]~1, b[15]~1
    b[17],b[18],b[19],b[20] = b[18],b[17],b[20],b[19] -- abilities
    for _,o in ipairs({21,37,53}) do
      if b[o]==0xFD and b[o+1]==4 then b[o+2]=b[o+2]~1 end
    end
  end
  local a = head:byte(5)
  return {b=head:byte(1)~1, atk=head:byte(2)~1, tgt=head:byte(3)~1, eff=head:byte(4)~1,
    absent=((a&5)<<1)|((a&10)>>1), idx=pairs_(idx,2), buf=string.char(table.unpack(b)),
    mons=pairs_(mons,88), mine=theirs, theirs=mine, double=head:byte(6)==1}
end
function M.receive(msg)
  local kind,h = msg:match("^(%u+) ?(%x*)")
  if kind~="EV" then log("got "..tostring(kind).." ("..#(h or "").." chars)") end
  if kind=="ASK" then
    local p=parse(h:sub(7)); p.ask={kind=tonumber(h:sub(1,2),16),who=tonumber(h:sub(3,4),16),blocked=tonumber(h:sub(5,6),16)}
    queue[#queue+1]=p; return
  end
  if kind=="END" then ending=true
  elseif kind=="START" then queue,ending={parse(h)},false; queue[1].start=true
  elseif kind=="EV" and #queue<200 then queue[#queue+1]=parse(h) end
end
local function sync(p)
  write(INDEX,p.idx); write(MONS,p.mons); write(PARTY,p.mine); write(ENEMY,p.theirs)
  emu:write8(ATK,p.atk); emu:write8(TGT,p.tgt); emu:write8(EFF,p.eff); emu:write8(ABSENT,p.absent)
end
local function run(b,data)
  log(string.format("run command %d on battler %d (exec before=%x, %d queued)",data:byte(1),b,emu:read32(EXEC)&0xF,#queue))
  write(BUF+b*0x200,data); emu:write32(EXEC,emu:read32(EXEC)|(1<<b))
end
-- "Waiting" text in the battle message box. The game prints a Trainer's defeat speech through a RAM
-- pointer (sTrainerADefeatSpeech), so aim it at our text, print that string, then put it back.
local SPEECH,TEXT,speech = 0x020386B8,BUF+0x100,nil
local options,shown = nil,0                           -- saved text speed, frames the message has had
local MESSAGE_LIMIT = 90                              -- frames before the script ends the print itself
local function encode(s)
  return (s:gsub(".",function(c)
    local n=c:byte()
    if c:match("%u") then return string.char(n-65+0xBB) end
    if c:match("%l") then return string.char(n-97+0xD5) end
    return string.char(c=="\n" and 0xFE or c=="." and 0xAD or 0)
  end)).."\255"
end
local WAITING = encode("Waiting for the other\nplayer...")
function M.show_waiting()                             -- true once the print has been requested
  if emu:read32(EXEC)&1~=0 then return false end
  speech=speech or emu:read32(SPEECH)
  write(TEXT,WAITING); emu:write32(SPEECH,TEXT)
  local at=emu:read32(SB2)+0x14                       -- print this one message at Fast speed
  options=options or {at,emu:read8(at)}
  emu:write8(at,(options[2]&0xF8)|2)
  shown=0
  run(0,"\16\119\12\0"..string.rep("\0",64))          -- PRINTSTRING 12: the defeat speech
  return true
end
function M.tidy()                                     -- call every frame until the print is over
  if not speech then return end
  if emu:read32(EXEC)&1~=0 then
    shown=shown+1
    if shown<MESSAGE_LIMIT then return end
    local rev=emu:read8(0x080000BC)                   -- never reported done: finish it, text stays up
    emu:write32(CTRL,(rev==0 and 0x0802E3B4 or 0x0802E3C8)+1)
    emu:write32(EXEC,emu:read32(EXEC)&~1)
    log("ended the waiting message after its time limit")
  end
  emu:write32(SPEECH,speech); emu:write8(options[1],options[2])
  speech,options=nil,nil
end
local phase,used,wait = nil,{},0                      -- phase: "intro" or "play"
local function bag_remove(id)                         -- take a used item out of P2's real bag
  local sb,key = emu:read32(SB1),emu:read16(emu:read32(SB2)+0xF20)
  for _,pocket in ipairs({{0x310,42},{0x54C,43}}) do
    for i=0,pocket[2]-1 do
      local a=sb+pocket[1]+i*4
      if emu:read16(a)==id then
        local n=(emu:read16(a+2)~key)-1
        emu:write16(a+2,n~key); if n<=0 then emu:write16(a,0) end
        return
      end
    end
  end
end
local function restore()
  if snap then
    emu:clearKey(0)
    emu:loadStateBuffer(snap)
    for _,id in ipairs(used) do bag_remove(id) end
    console:log("Trainer Master: back to your own game")
  end
  queue,snap,ending,idle,phase,co,used = {},nil,false,0,nil,nil,{}
  speech,options = nil,nil
  skipfaint = {}
end
local function count(party) local n=0 for i=0,5 do if party:sub(i*100+1,i*100+4)~="\0\0\0\0" then n=i+1 end end return n end
local function launch(p)                              -- start a throwaway battle from wherever P2 is
  if not snap then snap = emu:saveStateBuffer() end
  local rev = emu:read8(0x080000BC)
  sync(p)
  emu:write32(EXEC,0); emu:write8(BUF,0); emu:write8(BUF+0x400,0)
  emu:write8(0x02024029,count(p.mine)); emu:write8(0x0202402A,count(p.theirs))
  emu:write32(FLAGS,p.double and 1 or 0)              -- "wild", so the game keeps our enemy party
  emu:write32(MAINS,0); emu:write32(MAINS+4,(rev==0 and 0x0800FD9C or 0x0800FDB0)+1); emu:write8(MAINS+0x438,0)
  phase,wait,co = "intro",0,nil
  log("loading the mirrored battle")
  return p
end
local function takeover()                             -- stop P2's own battle logic at its first menu
  local rev = emu:read8(0x080000BC)
  emu:write32(MAIN,(rev==0 and 0x0800760C or 0x08007620)+1)
  for b=0,3 do
    local f = b%2==0 and (rev==0 and 0x0802E3B4 or 0x0802E3C8) or (rev==0 and 0x08035A98 or 0x08035AAC)
    emu:write32(CTRL+b*4,f+1)
  end
  emu:write32(EXEC,0); emu:write32(FLAGS,emu:read32(FLAGS)|8)
  phase="play"
  log("intro done, "..#queue.." message(s) waiting")
end
local function choose(b,data)                         -- run a menu and wait for P2
  log("opening menu "..data:byte(1).." for battler "..b)
  run(b,data)
  while emu:read32(EXEC)&(1<<b)~=0 do coroutine.yield() end
  log("menu "..data:byte(1).." answered")
  return emu:readRange(BUFB+b*0x200,8)
end
local PERMS={"GAEM","GAME","GEAM","GEMA","GMAE","GMEA","AGEM","AGME","AEGM","AEMG","AMGE","AMEG",
 "EGAM","EGMA","EAGM","EAMG","EMGA","EMAG","MGAE","MGEA","MAGE","MAEG","MEGA","MEAG"}
local function packed_pp(m)                           -- all four PP values as one number
  local pid=emu:read32(m)
  local at=(PERMS[pid%24+1]:find("A")-1)*12
  return (emu:read32(m+32+at+8)~(pid~emu:read32(m+4)))&0xFFFFFFFF
end
local function order_bytes()                          -- party menu order: active Pokemon first
  local t,seen={},{}
  local function add(i) if not seen[i] then seen[i]=true; t[#t+1]=i end end
  add(emu:read16(INDEX)); if emu:read32(FLAGS)&1~=0 then add(emu:read16(INDEX+4)) end
  for i=0,5 do add(i) end
  local s=string.char(t[1]*16+t[2],t[3]*16+t[4],t[5]*16+t[6])
  write(ORDER,s); return s
end
local function move_data(b)
  local m,pp,max = MONS+b*0x58,{},{}
  for k=0,3 do
    local id=emu:read16(m+12+k*2)
    local base=emu:read8(0x08250C04+emu:read8(0x080000BC)*0x70+id*12+4)
    pp[#pp+1]=string.char(emu:read8(m+36+k))
    max[#max+1]=string.char(base+base*((emu:read8(m+0x3B)>>(k*2))&3)//5)
  end
  return string.char(20,emu:read32(FLAGS)&1,0,0)..emu:readRange(m+12,8)..table.concat(pp)..table.concat(max)
    ..emu:readRange(m,2)..emu:readRange(m+0x21,2)
end
local function menus(a,send)
  local out,i,switching = {},1,{}
  local who={}
  for b=0,2,2 do if a.who&(1<<(b~1))~=0 then who[#who+1]=b end end
  while who[i] do
    local b,o = who[i],nil
    local partner = switching[i==2 and who[1] or -1] or 6
    local function party(case)
      local s=order_bytes()
      local slot=choose(b,string.char(22,case,partner,0)..s.."\0"):byte(2)
      if slot<6 and a.blocked&(1<<slot)==0 and slot~=partner then return slot end
    end
    if a.kind==1 then
      local s=party(1)
      if s then switching[b]=s; o="s:"..s..":0:0" end
    else
      local act=choose(b,"\18\0\0\0"):byte(2)
      if act==0 then
        local r=choose(b,move_data(b))
        local ret=r:byte(3)|(r:byte(4)<<8)
        if ret~=0xFFFF then o="m:"..(ret&255)..":"..((ret>>8)~1)..":0" end
      elseif act==1 then
        local before={}
        for s=0,5 do local m=PARTY+s*100; before[emu:read32(m)]=emu:readRange(m,100) end
        local r=choose(b,"\21"..order_bytes())
        local item=r:byte(2)|(r:byte(3)<<8)
        if item>0 then
          local slot
          for s=0,5 do
            local m=PARTY+s*100
            local was=before[emu:read32(m)]           -- matched by Pokemon, whatever the menu order
            if was and emu:readRange(m,100)~=was then slot=s end
          end
          if item>=73 and item<=79 then slot=emu:read16(INDEX+b*2) end   -- X items: the one on the field
          if item<=12 then console:log("Trainer Master: balls cannot be thrown in a trainer battle")
          elseif item==24 or item==25 or item==33 or item==45 then console:log("Trainer Master: fainted Pokemon are out for the rest of the run")
          elseif slot then
            local m=PARTY+slot*100
            local pp=(item>=34 and item<=37) or item==138   -- PP items report PP in place of status
            o=string.format("i:%d:%d:%d:%d",slot,emu:read16(m+0x56),pp and packed_pp(m) or emu:read32(m+0x50),item)
            used[#used+1]=item
          else console:log("Trainer Master: that item has no effect here") end
        end
      elseif act==2 then
        local s=party(0)
        if s then switching[b]=s; o="s:"..s..":0:0" end
      elseif act==12 and i>1 then i=1; out,switching={},{}
      end
    end
    if o then out[i]=(b~1)..":"..o; i=i+1 end
    coroutine.yield()
  end
  if a.kind==1 then for _,wb in ipairs(who) do skipfaint[wb]=true end end
  main(function() send('{"player":2,"order":"'..table.concat(out,";")..'"}\n') end)
  if a.kind==0 then                                  -- stays up until P1's turn starts playing
    while not M.show_waiting() do coroutine.yield() end
    while speech do coroutine.yield(); M.tidy() end
  end
end
function M.play(connected,send)                       -- call every frame on P2; true = in the mirrored battle
  if not connected then restore(); return false end
  if queue[1] and queue[1].start then launch(table.remove(queue,1)); return true end
  if not snap then queue,ending={},false; return false end
  local busy=emu:read32(EXEC)&0xF
  if phase=="intro" then
    wait=wait+1
    if wait%30==0 then emu:addKey(0) elseif wait%30==4 then emu:clearKey(0) end
    for b=0,2,2 do
      if wait>30 and busy&(1<<b)~=0 and emu:read8(BUF+b*0x200)==18 then emu:clearKey(0); takeover(); return true end
    end
    if wait>2400 then console:log("Trainer Master: the mirrored battle did not start"); restore(); return false end
  elseif ending and (co or idle>90) then restore(); return false
  elseif co then
    local ok,err=coroutine.resume(co)
    while ok and coroutine.status(co)=="suspended" and err do   -- err is a call to run out here
      ok,err=coroutine.resume(co,pcall(err))
    end
    if not ok then console:log("Trainer Master: "..tostring(err)) end
    if coroutine.status(co)=="dead" then co=nil; log("menu sequence finished, "..#queue.." queued") end
  elseif busy~=0 then
    idle=idle+1
    if idle==300 then                            -- a faint animation that never ends: finish it ourselves
      for b=0,2,2 do
        if busy&(1<<b)~=0 and emu:read8(BUF+b*0x200)==10 then
          local rev=emu:read8(0x080000BC)
          emu:write32(CTRL+b*4,(rev==0 and 0x0802E3B4 or 0x0802E3C8)+1)
          emu:write32(EXEC,emu:read32(EXEC)&~(1<<b))
          log("a faint animation never finished on battler "..b..": ended it")
        end
      end
    end
    if idle>=180 and idle%300==0 then
      log(string.format("stuck %ds: busy flags %x, cmd A0=%d A1=%d A2=%d A3=%d, main=%08x, ctrl0=%08x ctrl1=%08x, %d queued",idle//60,busy,
        emu:read8(BUF),emu:read8(BUF+0x200),emu:read8(BUF+0x400),emu:read8(BUF+0x600),emu:read32(MAIN),emu:read32(CTRL),emu:read32(CTRL+4),#queue))
    end
  elseif busy==0 then
    local p=table.remove(queue,1)
    if not p then
      idle=idle+1
      if idle==600 and not ending then log("stuck: nothing received from P1 to show") end
    else
      idle=0
      log(string.format("next item: battler %d, command %d%s",p.b,p.buf:byte(1),p.ask and " (ASK)" or ""))
      sync(p)
      local cmd=p.buf:byte(1)
      if cmd==5 then skipfaint[p.b]=nil end
      if p.ask then co=coroutine.create(function() menus(p.ask,send) end)
      elseif cmd==10 and skipfaint[p.b] then      -- the switch menu already redrew the field without it
        skipfaint[p.b]=nil; log("skipped a faint animation for battler "..p.b)
      else run(p.b,p.buf) end
    end
  end
  return true
end
return M
