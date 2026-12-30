local ACCEPTED, NOOP = 1, 2

local function init(env)
    if Component and Component.Processor then
        env.speller = Component.Processor(env.engine, '', 'speller')
    end
end

local function process(key, env)
    local ctx = env.engine.context
    local letter = key.keycode
    if not env.speller or not ctx:get_option('xuma_press_unique_commit')
        or key:release() or key:ctrl() or key:alt() or key:super()
        or letter < 97 or letter > 122 or ctx.caret_pos ~= #ctx.input then
        return NOOP
    end

    local result = env.speller:process_key_event(key)
    -- 只恢复连续四个字母的唯一候选上屏，反查、标点和编辑仍交给原方案。
    local input = ctx.input
    if result == ACCEPTED and #input == 4 and input:match('^[a-z]+$') and ctx:has_menu() then
        local seg = ctx.composition:back()
        local cand = seg:get_selected_candidate()
        if cand and cand.start == 0 and cand._end == 4 and seg.menu:prepare(2) == 1 then
            local original = cand:get_genuine()
            if original.type == 'table' or original.type == 'user_table' or original:get_dynamic_type() == 'Simple' then
                ctx:confirm_current_selection()
            end
        end
    end
    return result
end

return {init = init, func = process}
