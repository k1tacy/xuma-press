local rules = require('xuma_press_collisions')

local function exact(cand)
    local original = cand:get_genuine()
    return cand.start == 0 and cand._end == 4
        and original.type ~= 'completion' and original.type ~= 'sentence'
end

local function filter(translation, env)
    local context = env.engine.context
    local code = context.input
    local rule = #code == 4 and context.caret_pos == 4 and rules[code]
    if not rule or not context:get_option('xuma_press_collision') then
        for cand in translation:iter() do yield(cand) end
        return
    end

    local high, next_char = rule[1], rule[2]
    local waiting = nil
    local first = true
    for cand in translation:iter() do
        if first then
            first = false
            if cand.text == high and exact(cand) then
                waiting = {cand}
            else
                yield(cand)
            end
        elseif waiting and cand.text == next_char and exact(cand) then
            yield(cand)
            for _, pending in ipairs(waiting) do yield(pending) end
            waiting = nil
        elseif waiting then
            waiting[#waiting + 1] = cand
        else
            yield(cand)
        end
    end
    -- 次字被别的开关过滤时，保持原顺序。
    if waiting then
        for _, pending in ipairs(waiting) do yield(pending) end
    end
end

return filter
