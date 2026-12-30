local rules = require('xuma_press_collisions')
local char_data = require('xuma_press_chars')

local function make_set(chars)
    local result = {}
    for _, cp in utf8.codes(chars) do
        if cp > 127 then result[utf8.char(cp)] = true end
    end
    return result
end

local gb = make_set(char_data.gb)
local other_common = make_set(char_data.other_common)

local function init(env)
    -- 只用来判断补全词有没有一、二简，作为词语之间的排序依据，不添加任何词条。
    env.codes = ReverseDb('build/xuma_forfudan.reverse.bin')
end

local function passthrough(translation)
    for cand in translation:iter() do yield(cand) end
end

local function exact(cand)
    local kind = cand:get_genuine().type
    return kind ~= 'completion' and kind ~= 'sentence'
end

local function han(text)
    local cp = utf8.codepoint(text)
    -- 兼容部首和字根符号不是标点，不能挤占常用单字的选位。
    return cp and ((cp >= 0x2e80 and cp <= 0x2fdf) or (cp >= 0x31c0 and cp <= 0x31ef)
        or (cp >= 0x3400 and cp <= 0x9fff) or (cp >= 0xf900 and cp <= 0xfaff)
        or (cp >= 0x20000 and cp <= 0x33fff))
end

local function short_rank(cand, env, first)
    if cand.start ~= 0 or cand._end ~= 3 or cand:get_genuine().type == 'sentence' then return 8 end
    local text = cand.text
    local size = utf8.len(text)
    if size == 1 then
        -- 保留原有精确单字首选和精确符号（如 qwu 的叠字符）。
        if exact(cand) and (first or not han(text)) then return 1 end
        if gb[text] then return exact(cand) and 2 or 3 end
        if other_common[text] then return 4 end
        return 7 -- 生僻字仍可翻页，不把常用词挡在生僻字后面。
    end
    if env.codes then
        local codes = env.codes:lookup(text)
        if codes and (' ' .. codes .. ' '):find(' [a-z][a-z]? ') then return 5 end
    end
    return 6
end

local function sort_short(translation, env)
    local buckets = {{}, {}, {}, {}, {}, {}, {}, {}}
    local first = true
    for cand in translation:iter() do
        local bucket = buckets[short_rank(cand, env, first)]
        bucket[#bucket + 1] = cand
        first = false
    end
    for _, bucket in ipairs(buckets) do
        for _, cand in ipairs(bucket) do yield(cand) end
    end
end

local function sort_full(translation, rule)
    local waiting, found, remaining
    local pos = {}
    for i = 2, #rule do pos[rule[i]] = i end
    local first = true
    for cand in translation:iter() do
        if first then
            first = false
            if cand.text == rule[1] and cand.start == 0 and cand._end == 4 and exact(cand) then
                waiting, found, remaining = {cand}, {}, #rule - 1
            else
                yield(cand)
            end
        elseif waiting then
            waiting[#waiting + 1] = cand
            local i = pos[cand.text]
            if i and not found[i] and cand.start == 0 and cand._end == 4 and exact(cand) then
                found[i] = cand
                remaining = remaining - 1
            end
            if remaining == 0 then
                for i = 2, #rule do yield(found[i]) end
                for _, pending in ipairs(waiting) do
                    if found[pos[pending.text]] ~= pending then yield(pending) end
                end
                waiting = nil
            end
        else
            yield(cand)
        end
    end
    -- 目标被其他开关过滤时，保持原顺序。
    if waiting then
        for _, cand in ipairs(waiting) do yield(cand) end
    end
end

local function filter(translation, env)
    local context = env.engine.context
    local code = context.input
    if context.caret_pos == #code then
        if #code == 3 and code:match('^[a-z]+$') and context:get_option('xuma_press_single_first') then
            return sort_short(translation, env)
        end
        if #code == 4 and rules[code] and context:get_option('xuma_press_collision') then
            return sort_full(translation, rules[code])
        end
    end
    return passthrough(translation)
end

return {init = init, func = filter}
