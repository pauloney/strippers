--- stripper.lua  (text-only phase)  VERSION 64
--- ================================
--- LuaLaTeX stripper: extract clean per-language text from a document
--- during compilation.  Supports both Babel and Polyglossia.
---
--- Changes from v55 (PUA ligatures):
---   v56: Polyglossia BCP-47 tags read natively from gloss-*.ldf files.
---   v57: BCP47_FALLBACK table removed; Babel uses \bbl@tbcp@<name> only.
---   v58: Math placeholder language fixed under Polyglossia (xpg_current_lang).
---   v59: Footnote extraction via groupcode='insert' in pre_linebreak_filter.
---   v60: Babel locale_cache pre-seeded at \begin{document}; English-family
---        locales normalized; trailing space added on language-change flush.
---   v61: Leading space added when starting a fragment after a language change.
---   v62: Polyglossia \selectlanguage patched via \apptocmd (not \AddToHook).
---   v63: Citation suppression removed; text extracted with Babel attribution.
---   v64: HarfBuzz discretionary ligature recovery via hb.shared.glyphs[gid].
---        tounicode.  Glyph ids above 0x10FFFF (HarfBuzz font-internal ids)
---        are now routed to pua_components alongside BMP/Plane15-16 PUA glyphs.
---        pua_components gains a second path: cp - gid_offset → glyph index →
---        hb.shared.glyphs[gid].tounicode → Unicode codepoint sequence.

local M = {}

-- ---------------------------------------------------------------------------
-- Node id / subtype constants
-- ---------------------------------------------------------------------------
local GLYPH     = node.id('glyph')
local GLUE      = node.id('glue')
local DISC      = node.id('disc')
local HLIST     = node.id('hlist')
local VLIST     = node.id('vlist')
local WHATSIT   = node.id('whatsit')
local MATH_NODE = node.id('math')
local LOCAL_PAR = (node.subtype and node.subtype('local_par')) or 6

-- ---------------------------------------------------------------------------
-- Unicode / ligature helpers
-- ---------------------------------------------------------------------------
local Uchar = unicode.utf8.char

local LIG = {
  [0x0132]='IJ',[0x0133]='ij',[0x0152]='OE',[0x0153]='oe',[0x017f]='s',
  [0xfb00]='ff',[0xfb01]='fi',[0xfb02]='fl',
  [0xfb03]='ffi',[0xfb04]='ffl',[0xfb05]='st',[0xfb06]='st',
}
local function glyph_str(cp)
  if cp < 0 or cp > 0x10FFFF then return '' end
  return LIG[cp] or Uchar(cp)
end

-- Recover text from a PUA or font-internal glyph node.
--
-- Path 1 (Lua renderer): LuaTeX populates n.components for ligatures it
--   forms itself.  Component chars are plain Unicode — walk and decode them.
--
-- Path 2 (HarfBuzz renderer): HarfBuzz uses font-internal glyph ids that
--   are above 0x10FFFF (cp = gid_offset + glyph_index).  n.components is
--   nil.  The Unicode mapping is in fontdata.hb.shared.glyphs[gid].tounicode,
--   a string of 4-hex-digit codepoints e.g. "00540068" for Th.
local function pua_components(glyph_node)
  -- Path 1: component list (Lua renderer)
  local comp = glyph_node.components
  if comp then
    local parts = {}
    while comp do
      if comp.id == GLYPH then
        local c = comp.char
        if c >= 0 and c <= 0x10FFFF then
          parts[#parts+1] = glyph_str(c)
        end
      end
      comp = comp.next
    end
    if #parts > 0 then return table.concat(parts) end
  end
  -- Path 2: HarfBuzz glyph → Unicode via hb.shared.glyphs[gid].tounicode.
  -- Under HarfBuzz, cp = gid_offset + glyph_index.  The tounicode string
  -- is stored in hb.shared.glyphs, not in fontdata.characters.
  local fnt = glyph_node.font
  local cp  = glyph_node.char
  if fnt then
    local ok, fontdata = pcall(font.getfont, fnt)
    if ok and fontdata then
      local hbshared = fontdata.hb and fontdata.hb.shared
      if hbshared then
        local gid_offset = hbshared.gid_offset or 0
        local gid        = cp - gid_offset
        local glyphs     = hbshared.glyphs
        if glyphs then
          local g = glyphs[gid]
          if g and g.tounicode then
            local parts = {}
            for hex in g.tounicode:gmatch('%x%x%x%x') do
              local u = tonumber(hex, 16)
              if u and u >= 0x20 and u <= 0x10FFFF then
                parts[#parts+1] = glyph_str(u)
              end
            end
            if #parts > 0 then return table.concat(parts) end
          end
        end
      end
    end
  end
  return ''
end

local function trim(s)
  return (s:gsub('^%s*(.-)%s*$', '%1'))
end

-- ---------------------------------------------------------------------------
-- Configuration
-- ---------------------------------------------------------------------------
local cfg = { format='all', default_lang='en', jobname='output' }

-- ---------------------------------------------------------------------------
-- Language caches
-- ---------------------------------------------------------------------------
local lang_cache   = {}
local locale_cache = {}

-- ---------------------------------------------------------------------------
-- Babel BCP-47 lookup
-- ---------------------------------------------------------------------------
-- Babel sets \bbl@tbcp@<name> for every language it loads, so this is
-- always populated and no fallback table is needed.
local function locale_name_to_bcp47(name)
  if not name or name == '' or name == 'nil' then return nil end
  local ok, tag = pcall(function()
    return token.get_macro('bbl@tbcp@'..name)
  end)
  if ok and type(tag) == 'string' and tag ~= '' then
    return trim(tag)
  end
  return nil
end

-- ---------------------------------------------------------------------------
-- Babel locale attribute
-- ---------------------------------------------------------------------------
local BABEL_ATTR_LOCALE = nil

-- ---------------------------------------------------------------------------
-- Polyglossia support
-- ---------------------------------------------------------------------------
local xpg_active       = false
local xpg_current_lang = nil

-- Cache of langname -> BCP-47 tag read natively from Polyglossia's
-- gloss-*.ldf files via kpse.  Populated by setup_polyglossia().
local xpg_bcp47 = {}

-- Read the first bare "bcp47=TAG," line from gloss-<lang>.ldf.
local function bcp47_from_ldf(langname)
  local path = kpse.find_file('gloss-' .. langname .. '.ldf', 'tex')
  if not path then return nil end
  local fh = io.open(path, 'r')
  if not fh then return nil end
  local tag
  for line in fh:lines() do
    tag = line:match('^%s*bcp47%s*=%s*([%w%-]+)%s*,')
    if tag then break end
  end
  fh:close()
  return tag
end

function M.setup_polyglossia()
  texio.write_nl('stripper: Polyglossia detected, using AtBeginEnvironment hooks')
  xpg_active = true
  -- Read \xpg@loaded (the clist of all loaded language names) and build
  -- xpg_bcp47 from the gloss-*.ldf files — no TeX macro expansion needed.
  local ok, loaded = pcall(token.get_macro, 'xpg@loaded')
  if ok and loaded and loaded ~= '' then
    for langname in loaded:gmatch('[^,]+') do
      langname = langname:match('^%s*(.-)%s*$')
      if langname ~= '' then
        local tag = bcp47_from_ldf(langname)
        if tag then
          xpg_bcp47[langname] = tag
          texio.write_nl(('stripper:   xpg %s -> %s'):format(langname, tag))
        end
      end
    end
  end
end

function M.xpg_set_lang(name)
  -- Polyglossia-native lookup first, then Babel-native, then fallback table.
  local tag = xpg_bcp47[name]
           or locale_name_to_bcp47(name)
           or name
  xpg_current_lang = tag
end

function M.xpg_reset_lang()
  xpg_current_lang = nil
end

-- ---------------------------------------------------------------------------
-- Public: register_lang / register_all_langs
-- ---------------------------------------------------------------------------
function M.register_lang(id, tag)
  lang_cache[id] = tag
end

function M.register_all_langs()
  local ok, attr = pcall(function() return Babel.attr_locale end)
  if ok and attr then
    BABEL_ATTR_LOCALE = attr
    texio.write_nl('stripper: Babel.attr_locale = '..tostring(attr))

    -- Pre-seed locale_cache with every language registered in
    -- Babel.locale_props at \begin{document} time.  At this point
    -- only user-declared languages (via \usepackage[...]{babel} and
    -- \babelprovide) are present; Biblatex autolang locales are added
    -- later during paragraph processing.  Any locale_id NOT in
    -- locale_cache at walk time is therefore a Biblatex autolang locale
    -- and gets mapped to cfg.default_lang (citation text follows the
    -- surrounding document language).
    local ok2, props = pcall(function() return Babel.locale_props end)
    if ok2 and props then
      for id, entry in pairs(props) do
        local name = entry and entry.name
        if name and name ~= '' and name ~= 'nil' then
          local tag = locale_name_to_bcp47(name) or name
          locale_cache[id] = trim(tag)
          texio.write_nl(('stripper: pre-seed locale %d (%s) -> %s')
            :format(id, name, locale_cache[id]))
        end
      end
    end
  else
    texio.write_nl('stripper: Babel.attr_locale not available')
    texio.write_nl('stripper: Using n.lang + chardef mapping')
    local function get_lang_id(name)
      local ok2, tok = pcall(function() return token.create('l@'..name) end)
      if not ok2 or not tok then return nil end
      local ok3, idx = pcall(function() return tok.index end)
      if ok3 and type(idx) == 'number' and idx >= 0 then return idx end
      return nil
    end

    lang_cache[0] = cfg.default_lang
  end

  local ok_main, main_name = pcall(function()
    return token.get_macro('bbl@main@language')
  end)
  if not ok_main or not main_name or main_name == '' then
    ok_main, main_name = pcall(function()
      return token.get_macro('languagename')
    end)
  end
  if ok_main and main_name and main_name ~= '' then
    local main_tag = locale_name_to_bcp47(main_name)
    if main_tag then
      cfg.default_lang = trim(main_tag)
      local base = cfg.default_lang:match('^(%a+)%-')
      if base then cfg.base_lang_alias = base end
      texio.write_nl('stripper: base language: '..main_name..' -> '..cfg.default_lang)
    end
  end
  lang_cache[0] = cfg.default_lang
  texio.write_nl('stripper: register_all_langs done.')
end

-- ---------------------------------------------------------------------------
-- State
-- ---------------------------------------------------------------------------
local fragments       = {}
local curr_chars      = {}
local curr_lang       = nil
local last_lang       = nil
local curr_is_cjk     = false
local in_math         = false
local in_footnote     = false   -- true while walking an ins node
local math_lang_stack = {}
local math_kind_stack = {}

-- ---------------------------------------------------------------------------
-- CJK helper
-- ---------------------------------------------------------------------------
local function is_cjk(cp)
  return (cp >= 0x1100  and cp <= 0x11FF)
      or (cp >= 0x2E80  and cp <= 0x2FFF)
      or (cp >= 0x3000  and cp <= 0x9FFF)
      or (cp >= 0xA000  and cp <= 0xA4CF)
      or (cp >= 0xAC00  and cp <= 0xD7AF)
      or (cp >= 0xF900  and cp <= 0xFAFF)
      or (cp >= 0xFE10  and cp <= 0xFE1F)
      or (cp >= 0xFE30  and cp <= 0xFE4F)
      or (cp >= 0xFF00  and cp <= 0xFFEF)
      or (cp >= 0x20000 and cp <= 0x2FA1F)
end

-- ---------------------------------------------------------------------------
-- resolve_lang
-- ---------------------------------------------------------------------------
local function resolve_lang(glyph_node)
  -- Babel path: use node attribute
  if BABEL_ATTR_LOCALE then
    local locale_id = node.get_attribute(glyph_node, BABEL_ATTR_LOCALE)
    if locale_id and locale_id > 0 then
      local cached = locale_cache[locale_id]
      if not cached then
        cached = cfg.default_lang
        locale_cache[locale_id] = cached
      end
      -- Normalize English-family locales (en, en-US, en-GB, american,
      -- british, etc.) to cfg.default_lang so fragments merge correctly.
      if cached:match('^en') and cfg.default_lang:match('^en') then
        cached = cfg.default_lang
        locale_cache[locale_id] = cached
      end
      return cached
    end
    return curr_lang or last_lang or cfg.default_lang
  end

  -- Polyglossia / n.lang fallback path
  local id = glyph_node.lang
  local tag = lang_cache[id]
  if not tag then
    lang_cache[id] = cfg.default_lang
    tag = cfg.default_lang
  end
  -- Under Polyglossia, xpg_current_lang is always authoritative
  -- when set, since \AtBeginEnvironment fires correctly for all languages.
  -- We trust it over n.lang entirely.
  if xpg_active and xpg_current_lang then
    return xpg_current_lang
  end
  return tag
end

-- ---------------------------------------------------------------------------
-- Text / paragraph accumulation
-- ---------------------------------------------------------------------------
local function flush_word(trailing_space)
  if #curr_chars == 0 then
    if trailing_space then
      local last = fragments[#fragments]
      if last and last.kind == 'text' then
        if not last.content:match(' $') then
          last.content = last.content .. ' '
        end
      end
    end
    return
  end
  local word = table.concat(curr_chars)
  local lang = curr_lang or cfg.default_lang
  local last = fragments[#fragments]
  if last and last.kind == 'text' and last.language == lang then
    local sep = curr_is_cjk and '' or ' '
    last.content = last.content .. sep .. word
  else
    -- Add a leading space when returning from a different language so
    -- words on either side of a language transition are not joined.
    local prefix = ''
    if last and last.kind == 'text' and last.language ~= lang
       and not last.content:match(' $') then
      prefix = ' '
    elseif last and (last.kind == 'inline_math'
                     or last.kind == 'display_math') then
      prefix = ' '
    end
    fragments[#fragments+1] = {
      kind='text', language=lang, content=prefix..word,
      context= in_footnote and 'footnote' or 'body' }
  end
  if trailing_space then
    local cur = fragments[#fragments]
    if cur and cur.kind == 'text' and not cur.content:match(' $') then
      cur.content = cur.content .. ' '
    end
  end
  last_lang   = lang
  curr_chars  = {}
  curr_lang   = nil
  curr_is_cjk = false
end

local function end_paragraph()
  flush_word()
  last_lang = nil
  fragments[#fragments+1] = { kind='para_break', language='', content='' }
end

local function add_math_placeholder(kind, lang)
  local last = fragments[#fragments]
  if last and last.kind == 'text' and not last.content:match(' $') then
    last.content = last.content .. ' '
  end
  fragments[#fragments+1] = {
    kind=kind, language=lang, content='', context='body' }
end

-- ---------------------------------------------------------------------------
-- Node-list walker
-- ---------------------------------------------------------------------------
local function walk(head)
  local n = head
  while n do
    local nid = n.id

    if nid == MATH_NODE then
      if n.subtype == 0 then
        in_math = true
        local ml = (xpg_active and xpg_current_lang)
                or curr_lang
                or cfg.default_lang
        local mk = (n.display ~= nil and n.display ~= 0)
                   and 'display_math' or 'inline_math'
        math_lang_stack[#math_lang_stack+1] = ml
        math_kind_stack[#math_kind_stack+1] = mk
      else
        in_math = false
        local ml = cfg.default_lang
        local mk = 'inline_math'
        if #math_lang_stack > 0 then
          ml = table.remove(math_lang_stack)
          mk = table.remove(math_kind_stack)
        end
        add_math_placeholder(mk, ml)
      end

    elseif in_math then
      -- skip

    elseif nid == GLYPH then
      local cp = n.char
      -- Font-internal glyph ids (HarfBuzz) are above 0x10FFFF.
      -- BMP PUA: 0xE000-0xF8FF; Plane 15-16 PUA: 0xF0000-0x10FFFF.
      local is_pua = (cp >= 0xE000  and cp <= 0xF8FF)
                  or (cp >= 0xF0000 and cp <= 0x10FFFF)
      local is_font_internal = (cp > 0x10FFFF)
      if cp >= 0 and cp <= 0x10FFFF and not is_pua then
        local lang = resolve_lang(n)
        if curr_lang and curr_lang ~= lang then flush_word(true) end
        curr_lang   = lang
        curr_is_cjk = is_cjk(cp)
        curr_chars[#curr_chars+1] = glyph_str(cp)
      elseif is_pua or is_font_internal then
        -- PUA or font-internal glyph id (HarfBuzz: cp > 0x10FFFF):
        -- recover original characters via n.components or tounicode.
        local recovered = pua_components(n)
        if recovered ~= '' then
          local lang = resolve_lang(n)
          if curr_lang and curr_lang ~= lang then flush_word(true) end
          curr_lang   = lang
          curr_is_cjk = false
          curr_chars[#curr_chars+1] = recovered
        end
      end

    elseif nid == GLUE then
      if n.subtype == 13 then
        if curr_is_cjk then
          if n.width > 65536 then flush_word(true) end
        else
          if n.width > 0 then flush_word(false) end
        end
      else
        flush_word(false)
      end

    elseif nid == DISC then
      if n.replace then walk(n.replace) end

    elseif nid == WHATSIT and n.subtype == LOCAL_PAR then
      end_paragraph()

    elseif nid == HLIST then
      walk(n.head)

    elseif nid == VLIST then
      walk(n.head)
      end_paragraph()
    end

    n = n.next
  end
end

-- ---------------------------------------------------------------------------
-- Raw text extraction from node list (fallback for hpack_filter languages)
-- ---------------------------------------------------------------------------
local function raw_extract(head, lang)
  local chars = {}
  local n = head
  while n do
    if n.id == GLYPH then
      chars[#chars+1] = glyph_str(n.char)
    elseif n.id == GLUE and n.subtype == 13 and n.width > 65536 then
      chars[#chars+1] = ' '
    elseif n.id == HLIST and n.head then
      -- recurse into hlists
      local sub = {}
      local m = n.head
      while m do
        if m.id == GLYPH then sub[#sub+1] = glyph_str(m.char) end
        m = m.next
      end
      if #sub > 0 then chars[#chars+1] = table.concat(sub) end
    end
    n = n.next
  end
  local text = trim(table.concat(chars))
  if text ~= '' then
    fragments[#fragments+1] = {
      kind='text', language=lang, content=text, context='body' }
  end
end

local function cb_pre_linebreak(head, groupcode)
  in_math     = false
  -- groupcode == "insert" means this paragraph is footnote (or other
  -- insert) content, typeset in its own pre_linebreak_filter call with
  -- the correct language context already active.
  in_footnote = (groupcode == 'insert')
  local frags_before = #fragments
  local saved_xpg = xpg_current_lang
  walk(head)
  -- Polyglossia fallback: some languages (e.g. Greek) are processed
  -- entirely by hpack_filter before pre_linebreak fires, so their
  -- glyphs never reach walk(). If the paragraph produced no new
  -- fragments, extract text directly from the node list using the
  -- language saved at paragraph start.
  if xpg_active and saved_xpg and #fragments == frags_before then
    raw_extract(head, saved_xpg)
  end
  end_paragraph()
  in_footnote = false
  return head
end

-- ---------------------------------------------------------------------------
-- Output helpers
-- ---------------------------------------------------------------------------
local function all_langs()
  local seen, order = {}, {}
  for _,f in ipairs(fragments) do
    if f.kind ~= 'para_break' and not seen[f.language] then
      seen[f.language]=true; order[#order+1]=f.language
    end
  end
  return order
end

local function text_only(lang)
  local p = {}
  local last_was_break = true
  for _,f in ipairs(fragments) do
    if f.kind == 'para_break' then
      if not last_was_break then p[#p+1]='\n\n'; last_was_break=true end
    elseif f.language == lang then
      last_was_break = false
      if     f.kind=='text'         then p[#p+1]=f.content
      elseif f.kind=='inline_math'  then p[#p+1]=' [MATH] '
      elseif f.kind=='display_math' then p[#p+1]='\n[DISPLAY MATH]\n'
      end
    end
  end
  local r = table.concat(p):gsub('\n\n\n+','\n\n')
  return trim(r)
end

local function annotated(lang)
  local p, ni, nd = {}, 0, 0
  local last_was_break = true
  for _,f in ipairs(fragments) do
    if f.kind == 'para_break' then
      if not last_was_break then p[#p+1]='\n\n'; last_was_break=true end
    elseif f.language == lang then
      last_was_break = false
      if     f.kind=='text'         then p[#p+1]=f.content
      elseif f.kind=='inline_math'  then
        ni=ni+1; p[#p+1]=(' [INLINE_MATH_%d] '):format(ni)
      elseif f.kind=='display_math' then
        nd=nd+1; p[#p+1]=('\n[DISPLAY_MATH_%d]\n'):format(nd)
      end
    end
  end
  local r = table.concat(p):gsub('\n\n\n+','\n\n')
  return trim(r)
end

local function jstr(s)
  return '"'..s:gsub('\\','\\\\'):gsub('"','\\"')
              :gsub('\n','\\n'):gsub('\r','\\r'):gsub('\t','\\t')..'"'
end

local function to_json()
  local langs  = all_langs()
  local fparts, sparts, lparts = {}, {}, {}
  for _,f in ipairs(fragments) do
    if f.kind ~= 'para_break' then
      fparts[#fparts+1] =
        ('    {"kind":%s,"language":%s,"content":%s,"context":%s}')
        :format(jstr(f.kind),jstr(f.language),
                jstr(f.content),jstr(f.context))
    end
  end
  for _,l in ipairs(langs) do
    lparts[#lparts+1] = jstr(l)
    local nt,ni,nd = 0,0,0
    for _,f in ipairs(fragments) do
      if f.language==l then
        if     f.kind=='text'         then nt=nt+1
        elseif f.kind=='inline_math'  then ni=ni+1
        elseif f.kind=='display_math' then nd=nd+1 end
      end
    end
    sparts[#sparts+1] =
      ('    %s:{"text_fragments":%d,"inline_math":%d,"display_math":%d}')
      :format(jstr(l),nt,ni,nd)
  end
  return table.concat({
    '{',
    '  "source":'           ..jstr(cfg.jobname..'.tex')..',',
    '  "default_language":' ..jstr(cfg.default_lang)..',',
    '  "phase":'            ..jstr('text-only')..',',
    '  "languages_found":['..table.concat(lparts,',')..'],',
    '  "fragments":[\n'     ..table.concat(fparts,',\n')..'\n  ],',
    '  "summary":{\n'       ..table.concat(sparts,',\n')..'\n  }',
    '}',
  }, '\n')
end

local function write_file(path, content)
  local fh, err = io.open(path, 'w')
  if not fh then
    texio.write_nl('stripper: ERROR: cannot write '..path..': '..(err or ''))
    return
  end
  fh:write(content); fh:close()
  texio.write_nl('stripper:   -> '..path)
end

-- ---------------------------------------------------------------------------
-- Public API
-- ---------------------------------------------------------------------------




function M.init(opts)
  cfg.format  = opts.format  or 'all'
  cfg.jobname = opts.jobname or 'output'
  local user_lang = opts.default_lang or 'en'
  if user_lang ~= 'en' then
    cfg.default_lang = user_lang
  end
  lang_cache[0] = cfg.default_lang

  local cb_name = 'pre_linebreak_filter'
  local cb_desc = 'stripper.text'
  local ok1 = pcall(function()
    luatexbase.add_to_callback(cb_name, cb_pre_linebreak, cb_desc)
  end)
  if not ok1 then
    texio.write_nl('stripper: '..cb_name..' is exclusive and taken.')
    texio.write_nl('stripper: Attempting to wrap existing handler...')
    local existing_fn, existing_desc
    local ok_get, handler = pcall(function()
      return luatexbase.callback_handlers[cb_name]
    end)
    if ok_get and type(handler) == 'table' and #handler > 0 then
      existing_fn   = handler[1].func
      existing_desc = handler[1].description
    elseif ok_get and type(handler) == 'function' then
      existing_fn = handler
    end
    if existing_fn then
      pcall(function()
        luatexbase.remove_from_callback(cb_name, existing_desc or '')
      end)
      local wrapped = existing_fn
      local ok2 = pcall(function()
        luatexbase.add_to_callback(cb_name, function(head, gc)
          local h = wrapped(head, gc)
          if h == true then h = head end
          return cb_pre_linebreak(h or head, gc)
        end, cb_desc)
      end)
      if ok2 then
        texio.write_nl('stripper: wrapped existing handler OK.')
      else
        texio.write_nl('stripper: ERROR: wrapping failed.')
      end
    else
      texio.write_nl('stripper: ERROR: cannot find existing handler to wrap.')
    end
  end
  texio.write_nl('stripper: ready  format='..cfg.format
    ..'  default-lang='..cfg.default_lang)
end

function M.finish()
  flush_word()
  local fmt   = cfg.format
  local job   = cfg.jobname

  if cfg.base_lang_alias then
    local alias    = cfg.base_lang_alias
    local specific = cfg.default_lang
    for _,f in ipairs(fragments) do
      if f.language == alias then f.language = specific end
    end
  end

  local langs = all_langs()
  texio.write_nl('')
  texio.write_nl(('='):rep(62))
  texio.write_nl('  stripper: Extraction summary  [text-only phase]')
  texio.write_nl(('='):rep(62))
  texio.write_nl('  Source        : '..job..'.tex')
  texio.write_nl('  Default lang  : '..cfg.default_lang)
  texio.write_nl('  Languages     : '..table.concat(langs, ', '))
  texio.write_nl('  Format        : '..fmt)
  texio.write_nl('')
  for _,lang in ipairs(langs) do
    local nt,ni,nd = 0,0,0
    for _,f in ipairs(fragments) do
      if f.language==lang then
        if     f.kind=='text'         then nt=nt+1
        elseif f.kind=='inline_math'  then ni=ni+1
        elseif f.kind=='display_math' then nd=nd+1 end
      end
    end
    texio.write_nl(('  [%-12s]  text=%4d  inline=%3d  display=%3d')
      :format(lang,nt,ni,nd))
  end
  texio.write_nl('\n  Files:')
  for _,lang in ipairs(langs) do
    if fmt=='plain' or fmt=='all' then
      local t = text_only(lang)
      if t~='' then write_file(job..'.'..lang..'.txt', t) end
    end
    if fmt=='annotated' or fmt=='all' then
      local a = annotated(lang)
      if a~='' then write_file(job..'.'..lang..'.annotated.txt', a) end
    end
  end
  if fmt=='json' or fmt=='all' then
    write_file(job..'.extracted.json', to_json())
  end
  texio.write_nl(('='):rep(62))
  pcall(function()
    luatexbase.remove_from_callback('pre_linebreak_filter', 'stripper.text')
  end)
end

return M
