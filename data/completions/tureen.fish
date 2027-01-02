# fish completion for tureen, Tureen's command line. Installed where fish looks for vendors' completions
# (data/meson.build). The commands and their options are fixed text, kept in step with the command line's parsers
# by tests/test_cli_complete.py. The names of hosts, collections, tools, sessions, settings, recipes, saved agents,
# projects, skills, a recipe's variables and the roles the user added come from `tureen complete`, which asks a Tureen that is
# running and never starts one: with none running, nothing is offered. fish escapes each name as one word as it
# inserts it.

# Whether the command line is at the command PATH (the command, and the command of a group: "collections add"),
# with COUNT arguments typed after it: a number, or +N for N or more; any number when COUNT is not given. --file
# takes a value but in `recipe run`, where it says that the argument is a file; --yes, but in `skills` and `revert`.
function __tureen_at
    set -l words (commandline -opc)
    set -e words[1]
    set -l groups agents collections history hosts memory projects recipe rules settings skills tools
    set -l path
    set -l count 0
    set -l skip 0
    for word in $words
        if test $skip -eq 1
            set skip 0
            continue
        end
        if test "$word" = --file; and test "$path" = 'recipe run'
            continue
        end
        if test "$word" = --yes; and contains -- "$path[1]" skills revert
            continue
        end
        switch $word
            case '--*=*'
            case --agent --allow-folder --args --budget --context-size --continue --count --document --fallback --file --folder --format --from --host --image --kind --limit --max-minutes --max-turns --model -o --output --page --place --profile --project --query --question --role --run --schema --skill --sort --state --system --tool --tools --var --yes
                set skip 1
            case '-*'
            case '*'
                if test (count $path) -eq 0
                    set path $word
                else if test (count $path) -eq 1; and contains -- $path[1] $groups
                    set -a path $word
                else
                    set count (math $count + 1)
                end
        end
    end
    test "$path" = "$argv[1]"; or return 1
    switch "$argv[2]"
        case ''
            return 0
        case '+*'
            test $count -ge (string sub -s 2 -- $argv[2])
        case '*'
            test $count -eq $argv[2]
    end
end

function __tureen_names
    tureen complete $argv[1] 2>/dev/null </dev/null
end

# --args @FILE: the files, after the @.
function __tureen_argument_files
    set -l typed (commandline -ct)
    string match -q -- '@*' $typed; or return
    for found in (__fish_complete_path (string sub -s 2 -- $typed))
        echo "@$found"
    end
end

# --var of `recipe run`: the variables of the recipe named as its first argument, each as NAME=.
function __tureen_variables
    set -l words (commandline -opc)
    set -l skip 0
    for word in $words[4..-1]
        if test $skip -eq 1
            set skip 0
            continue
        end
        switch $word
            case '--*=*'
            case --var --yes
                set skip 1
            case '-*'
            case '*'
                tureen complete variables $word 2>/dev/null </dev/null
                return
        end
    end
end

# --tools: all, none, or tool names parted by commas; the name after the last comma is the one completed.
function __tureen_tool_set
    set -l before (string replace -r '[^,]*$' '' -- (commandline -ct))
    test -z "$before"; and printf '%s\n' all none
    for name in (__tureen_names tools)
        echo "$before$name"
    end
end

complete -c tureen -f

# tureen
complete -c tureen -n '__tureen_at ""' -s h -l help -d 'Show the help and exit'
complete -c tureen -n '__tureen_at ""' -l version -d 'Show the version and exit'
complete -c tureen -n '__tureen_at ""' -a agents -d 'List, show, import, export and delete saved agents'
complete -c tureen -n '__tureen_at ""' -a chat -d 'Ask a model, as a chat does'
complete -c tureen -n '__tureen_at ""' -a collections -d 'List, create, fill, build and delete collections'
complete -c tureen -n '__tureen_at ""' -a decide -d 'Ask a decision model questions about a text'
complete -c tureen -n '__tureen_at ""' -a diagram -d 'Draw a Mermaid diagram as text or as a picture'
complete -c tureen -n '__tureen_at ""' -a history -d 'List, show, compact and export sessions'
complete -c tureen -n '__tureen_at ""' -a hosts -d 'List and test the hosts'
complete -c tureen -n '__tureen_at ""' -a image -d 'Make images from a prompt'
complete -c tureen -n '__tureen_at ""' -a mcp -d 'Serve Tureen’s tools to an MCP client over standard input and output'
complete -c tureen -n '__tureen_at ""' -a memory -d 'List the notes agents keep between sessions'
complete -c tureen -n '__tureen_at ""' -a models -d 'List the models a command may use'
complete -c tureen -n '__tureen_at ""' -a quick-ask -d 'Open quick ask, a small window to ask a model a question'
complete -c tureen -n '__tureen_at ""' -a projects -d 'List the projects and read their plans'
complete -c tureen -n '__tureen_at ""' -a recipe -d 'List, show, run, import and export recipes'
complete -c tureen -n '__tureen_at ""' -a revert -d 'Put back the files a run changed'
complete -c tureen -n '__tureen_at ""' -a rules -d 'List the remembered answers to approvals'
complete -c tureen -n '__tureen_at ""' -a run -d 'Give a model a task to work on with Tureen’s tools'
complete -c tureen -n '__tureen_at ""' -a search -d 'Search a collection for passages'
complete -c tureen -n '__tureen_at ""' -a settings -d 'List, read, export and import the settings'
complete -c tureen -n '__tureen_at ""' -a skills -d 'List, add, update and remove skills, and switch them on and off'
complete -c tureen -n '__tureen_at ""' -a tools -d 'List and call tools'

# What every command that starts a run takes.
for command in chat decide image models 'recipe run' run search 'tools call'
    complete -c tureen -n "__tureen_at '$command'" -l json -d 'Print the events of the run as JSON'
    complete -c tureen -n "__tureen_at '$command'" -l trace -d 'Print the reasoning, the tool calls and their results'
    complete -c tureen -n "__tureen_at '$command'" -l no-stream -d 'Print the answer whole at the end'
    complete -c tureen -n "__tureen_at '$command'" -l yes -x -a 'paid read write network' -d 'Do not ask about calls of this class'
    complete -c tureen -n "__tureen_at '$command'" -l ask-window -d 'With no terminal, wait for an answer in the window'
    complete -c tureen -n "__tureen_at '$command'" -l save -d 'Keep this in the history'
    complete -c tureen -n "__tureen_at '$command'" -l no-log -d 'Keep nothing of this'
end
# What every command and every command of a group takes.
for command in agents 'agents list' 'agents show' 'agents import' 'agents export' 'agents delete' chat collections 'collections list' 'collections create' 'collections add' 'collections build' 'collections delete' decide diagram history 'history list' 'history show' 'history plan' 'history changes' 'history compact' 'history export' hosts 'hosts list' 'hosts test' 'hosts account' image memory 'memory list' models projects 'projects list' 'projects plans' 'projects plan' recipe 'recipe list' 'recipe show' 'recipe run' 'recipe import' 'recipe export' revert rules 'rules list' run search settings 'settings list' 'settings get' 'settings model' 'settings export' 'settings import' skills 'skills list' 'skills show' 'skills on' 'skills off' 'skills add' 'skills update' 'skills remove' 'skills check' 'skills search' tools 'tools list' 'tools call'
    complete -c tureen -n "__tureen_at '$command'" -s h -l help -d 'Show the help and exit'
end

# tureen agents
complete -c tureen -n '__tureen_at "agents"' -a list -d 'List the saved agents'
complete -c tureen -n '__tureen_at "agents"' -a show -d 'Show a saved agent'
complete -c tureen -n '__tureen_at "agents"' -a import -d 'Import an agent from a file'
complete -c tureen -n '__tureen_at "agents"' -a export -d 'Write a saved agent out as a JSON file'
complete -c tureen -n '__tureen_at "agents"' -a delete -d 'Delete a saved agent'
complete -c tureen -n '__tureen_at "agents list"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "agents show"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "agents show" 0' -a '(__tureen_names agents)'
complete -c tureen -n '__tureen_at "agents import"' -l dry-run -d 'Only check it, and keep nothing'
complete -c tureen -n '__tureen_at "agents import"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "agents import" 0' -F
complete -c tureen -n '__tureen_at "agents export"' -s o -l output -r -F -d 'A new file, or a folder'
complete -c tureen -n '__tureen_at "agents export" 0' -a '(__tureen_names agents)'
complete -c tureen -n '__tureen_at "agents delete" 0' -a '(__tureen_names agents)'
complete -c tureen -n '__tureen_at "agents delete"' -l yes-delete -d 'Delete without asking'

# tureen chat
complete -c tureen -n '__tureen_at "chat"' -l system -x -d 'System prompt'
complete -c tureen -n '__tureen_at "chat"' -l image -r -F -d 'An image to send'
complete -c tureen -n '__tureen_at "chat"' -l document -r -F -d 'A PDF to send, as its text to a model that reads none'
complete -c tureen -n '__tureen_at "chat"' -l file -r -F -d 'A text file to send'
complete -c tureen -n '__tureen_at "chat"' -l schema -r -F -d 'A JSON Schema the reply must fit'
complete -c tureen -n '__tureen_at "chat"' -l tool -x -a '(__tureen_names tools)' -d 'A tool the model may call'
complete -c tureen -n '__tureen_at "chat"' -l continue -x -a '(__tureen_names sessions)' -d 'A new turn in this session'
complete -c tureen -n '__tureen_at "chat"' -l host -x -a '(__tureen_names hosts)' -d 'The host of the model'
complete -c tureen -n '__tureen_at "chat"' -l model -x -d 'The model'
complete -c tureen -n '__tureen_at "chat"' -l role -x -a 'writer orchestrator planner (__tureen_names chat-roles)' -d 'A role whose model to use'
complete -c tureen -n '__tureen_at "chat"' -l project -x -a '(__tureen_names projects)' -d 'The project the new session is made in'

# tureen collections
complete -c tureen -n '__tureen_at "collections"' -a list -d 'List the collections'
complete -c tureen -n '__tureen_at "collections"' -a create -d 'Create a collection'
complete -c tureen -n '__tureen_at "collections"' -a add -d 'Add files to a collection'
complete -c tureen -n '__tureen_at "collections"' -a build -d 'Prepare the documents of a collection for search'
complete -c tureen -n '__tureen_at "collections"' -a delete -d 'Delete a collection'
complete -c tureen -n '__tureen_at "collections list"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "collections create"' -l host -x -a '(__tureen_names hosts)' -d 'The host'
complete -c tureen -n '__tureen_at "collections create"' -l model -x -d 'The embedding model of the host'
complete -c tureen -n '__tureen_at "collections create"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "collections add" 0' -a '(__tureen_names collections)'
complete -c tureen -n '__tureen_at "collections add" +1' -F
complete -c tureen -n '__tureen_at "collections build" 0' -a '(__tureen_names collections)'
complete -c tureen -n '__tureen_at "collections delete" 0' -a '(__tureen_names collections)'
complete -c tureen -n '__tureen_at "collections delete"' -l yes-delete -d 'Delete without asking'

# tureen decide
complete -c tureen -n '__tureen_at "decide"' -l state -x -d 'What the questions are asked about'
complete -c tureen -n '__tureen_at "decide"' -l question -x -d 'A question: NAME=TYPE[:CHOICES]'
complete -c tureen -n '__tureen_at "decide"' -l criteria -x -d 'What is asked of a question: NAME=TEXT'
complete -c tureen -n '__tureen_at "decide"' -l image -r -F -d 'An image the questions are also about'
complete -c tureen -n '__tureen_at "decide"' -l host -x -a '(__tureen_names hosts)' -d 'The host of the model'
complete -c tureen -n '__tureen_at "decide"' -l model -x -d 'The model'
complete -c tureen -n '__tureen_at "decide"' -l role -x -a 'judge (__tureen_names decision-roles)' -d 'A role whose model to use'
complete -c tureen -n '__tureen_at "decide"' -l project -x -a '(__tureen_names projects)' -d 'The project the new session is made in'

# tureen diagram
complete -c tureen -n '__tureen_at "diagram" 0' -F
complete -c tureen -n '__tureen_at "diagram"' -s o -l output -r -F -d 'A new SVG or PNG file to write to'
complete -c tureen -n '__tureen_at "diagram"' -l check -d 'Only check the diagram'
complete -c tureen -n '__tureen_at "diagram"' -l dark -d 'Draw the picture in the dark colours'
complete -c tureen -n '__tureen_at "diagram"' -l json -d 'Print the result as JSON, without the picture'

# tureen history
complete -c tureen -n '__tureen_at "history"' -a list -d 'List the sessions, newest first'
complete -c tureen -n '__tureen_at "history"' -a show -d 'Show a session'
complete -c tureen -n '__tureen_at "history"' -a plan -d 'Show the plan of a session'
complete -c tureen -n '__tureen_at "history"' -a changes -d 'List the files a session’s runs changed'
complete -c tureen -n '__tureen_at "history"' -a compact -d 'Compact a chat or the session of an agent'
complete -c tureen -n '__tureen_at "history"' -a export -d 'Write a session out as Markdown or JSON'
complete -c tureen -n '__tureen_at "history list"' -l activity -d 'List what commands did'
complete -c tureen -n '__tureen_at "history list"' -l kind -x -a 'chat comparison conversation decision image agent tool' -d 'Only sessions of this kind'
complete -c tureen -n '__tureen_at "history list"' -l limit -x -d 'The most sessions to list'
complete -c tureen -n '__tureen_at "history list"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "history show"' -l json -d 'Print the session and its runs as JSON'
complete -c tureen -n '__tureen_at "history show" 0' -a '(__tureen_names sessions)'
complete -c tureen -n '__tureen_at "history plan"' -l version -x -d 'Show this version of the plan document'
complete -c tureen -n '__tureen_at "history plan"' -l versions -d 'List the versions of the plan document'
complete -c tureen -n '__tureen_at "history plan"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "history plan" 0' -a '(__tureen_names sessions)'
complete -c tureen -n '__tureen_at "history changes"' -l run -x -d 'The files of this run'
complete -c tureen -n '__tureen_at "history changes"' -l session -d 'The files of the whole session'
complete -c tureen -n '__tureen_at "history changes"' -l diff -d 'Print each file’s changes after the list'
complete -c tureen -n '__tureen_at "history changes"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "history changes" 0' -a '(__tureen_names sessions)'
complete -c tureen -n '__tureen_at "history compact"' -l keep -x -d 'What the summary must not lose'
complete -c tureen -n '__tureen_at "history compact"' -l rebuild -d 'Write the summary from the full history'
complete -c tureen -n '__tureen_at "history compact"' -l dry-run -d 'Say what the next request would hold and compact nothing'
complete -c tureen -n '__tureen_at "history compact"' -l undo -d 'Undo the newest compact'
complete -c tureen -n '__tureen_at "history compact"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "history compact" 0' -a '(__tureen_names sessions)'
complete -c tureen -n '__tureen_at "history export"' -l format -x -a 'markdown json' -d 'markdown or json'
complete -c tureen -n '__tureen_at "history export"' -s o -l output -r -F -d 'A new file, or a folder'
complete -c tureen -n '__tureen_at "history export" 0' -a '(__tureen_names sessions)'

# tureen hosts
complete -c tureen -n '__tureen_at "hosts"' -a list -d 'List the hosts'
complete -c tureen -n '__tureen_at "hosts"' -a test -d 'Test whether the hosts answer'
complete -c tureen -n '__tureen_at "hosts list"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "hosts test"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "hosts test" 0' -a '(__tureen_names hosts)'
complete -c tureen -n '__tureen_at "hosts"' -a account -d "Show what is left on a host's account"
complete -c tureen -n '__tureen_at "hosts account"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "hosts account" 0' -a '(__tureen_names hosts)'

# tureen image
complete -c tureen -n '__tureen_at "image"' -s o -l output -r -F -d 'A file or a folder to write to'
complete -c tureen -n '__tureen_at "image"' -l count -x -d 'How many images, from 1 to 4'
complete -c tureen -n '__tureen_at "image"' -l host -x -a '(__tureen_names hosts)' -d 'The host of the model'
complete -c tureen -n '__tureen_at "image"' -l model -x -d 'The model'
complete -c tureen -n '__tureen_at "image"' -l role -x -a 'illustrator (__tureen_names image-roles)' -d 'A role whose model to use'
complete -c tureen -n '__tureen_at "image"' -l project -x -a '(__tureen_names projects)' -d 'The project the new session is made in'

# tureen memory
complete -c tureen -n '__tureen_at "memory"' -a list -d 'List the notes'
complete -c tureen -n '__tureen_at "memory list"' -l folder -x -a '(__fish_complete_directories)' -d 'Only the notes for this folder'
complete -c tureen -n '__tureen_at "memory list"' -l everywhere -d 'Only the notes for every folder'
complete -c tureen -n '__tureen_at "memory list"' -l json -d 'Print the result as JSON'

# tureen models
complete -c tureen -n '__tureen_at "models"' -l kind -x -a 'chat decision image embedding' -d 'The kind of model'
complete -c tureen -n '__tureen_at "models"' -l host -x -a '(__tureen_names hosts)' -d 'Only the models of this host'
complete -c tureen -n '__tureen_at "models"' -l query -x -d 'Only the models whose name holds these words'
complete -c tureen -n '__tureen_at "models"' -l limit -x -d 'The most models to list'

# tureen projects
complete -c tureen -n '__tureen_at "projects"' -a list -d 'List the projects'
complete -c tureen -n '__tureen_at "projects list"' -l json -d 'Print the projects as JSON'
complete -c tureen -n '__tureen_at "projects"' -a plans -d 'List the plans of a project'
complete -c tureen -n '__tureen_at "projects plans"' -l all -d 'List the finished plans too'
complete -c tureen -n '__tureen_at "projects plans"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "projects plans" 0' -a '(__tureen_names projects)'
complete -c tureen -n '__tureen_at "projects"' -a plan -d 'Print a plan of a project'
complete -c tureen -n '__tureen_at "projects plan"' -l version -x -d 'Print this version of the document alone'
complete -c tureen -n '__tureen_at "projects plan"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "projects plan" 0' -a '(__tureen_names projects)'

# tureen recipe
complete -c tureen -n '__tureen_at "recipe"' -a list -d 'List the recipes'
complete -c tureen -n '__tureen_at "recipe"' -a show -d 'Show a recipe'
complete -c tureen -n '__tureen_at "recipe"' -a run -d 'Run a recipe'
complete -c tureen -n '__tureen_at "recipe"' -a import -d 'Import a recipe from a file'
complete -c tureen -n '__tureen_at "recipe"' -a export -d 'Write a recipe out as a JSON file'
complete -c tureen -n '__tureen_at "recipe list"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "recipe show"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "recipe show" 0' -a '(__tureen_names recipes)'
complete -c tureen -n '__tureen_at "recipe run"' -l file -d 'The argument is a file'
complete -c tureen -n '__tureen_at "recipe run"' -l name -d 'The argument is a recipe’s name'
complete -c tureen -n '__tureen_at "recipe run"' -l var -x -a '(__tureen_variables)' -d 'A variable’s value: NAME=VALUE, or NAME=@PATH'
complete -c tureen -n '__tureen_at "recipe run"' -l explain -d 'Print what would run, and run nothing'
complete -c tureen -n '__tureen_at "recipe run"' -l folder -x -a '(__fish_complete_directories)' -d 'For a recipe that works in a folder, the folder it works in'
complete -c tureen -n '__tureen_at "recipe run"' -l allow-folder -x -a '(__fish_complete_directories)' -d 'A further folder the recipe may use'
complete -c tureen -n '__tureen_at "recipe run"' -l project -x -a '(__tureen_names projects)' -d 'The project the new session is made in'
complete -c tureen -n '__tureen_at "recipe run" 0; and not __fish_contains_opt file' -a '(__tureen_names recipes)'
complete -c tureen -n '__tureen_at "recipe run" 0; and __fish_contains_opt file' -F
complete -c tureen -n '__tureen_at "recipe import"' -l dry-run -d 'Only check it, and keep nothing'
complete -c tureen -n '__tureen_at "recipe import"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "recipe import" 0' -F
complete -c tureen -n '__tureen_at "recipe export"' -s o -l output -r -F -d 'A new file, or a folder'
complete -c tureen -n '__tureen_at "recipe export" 0' -a '(__tureen_names recipes)'

# tureen revert
complete -c tureen -n '__tureen_at "revert"' -l run -x -d 'Put back the changes of this run'
complete -c tureen -n '__tureen_at "revert"' -l file -r -F -d 'Put back this file alone'
complete -c tureen -n '__tureen_at "revert"' -l yes -d 'Put back without asking'
complete -c tureen -n '__tureen_at "revert"' -l anyway -d 'Also put back files that changed since'
complete -c tureen -n '__tureen_at "revert" 0' -a '(__tureen_names sessions)'

# tureen rules
complete -c tureen -n '__tureen_at "rules"' -a list -d 'List the rules'
complete -c tureen -n '__tureen_at "rules list"' -l json -d 'Print the result as JSON'

# tureen run
complete -c tureen -n '__tureen_at "run"' -l agent -x -a '(__tureen_names agents)' -d 'A saved agent whose settings the run starts from'
complete -c tureen -n '__tureen_at "run"' -l tools -x -a '(__tureen_tool_set)' -d 'The tools the model may call, parted by commas'
complete -c tureen -n '__tureen_at "run"' -l system -x -d 'What to tell the model besides Tureen’s rules'
complete -c tureen -n '__tureen_at "run"' -l max-turns -x -d 'The most turns, no more than the setting'
complete -c tureen -n '__tureen_at "run"' -l max-minutes -x -d 'The most minutes of work, no more than the setting'
complete -c tureen -n '__tureen_at "run"' -l plan-first -d 'Plan first, and wait for the plan to be approved'
complete -c tureen -n '__tureen_at "run"' -l no-skills -d 'Give the run no skills'
complete -c tureen -n '__tureen_at "run"' -l skill -x -a '(__tureen_names skills)' -d 'A skill to load for this run'
complete -c tureen -n '__tureen_at "run"' -l folder -x -a '(__fish_complete_directories)' -d 'Work in this folder, with the tools for files and commands'
complete -c tureen -n '__tureen_at "run"' -l allow-folder -x -a '(__fish_complete_directories)' -d 'A further folder the run may use'
complete -c tureen -n '__tureen_at "run"' -l host -x -a '(__tureen_names hosts)' -d 'The host of the model'
complete -c tureen -n '__tureen_at "run"' -l model -x -d 'The model'
complete -c tureen -n '__tureen_at "run"' -l role -x -a 'writer orchestrator planner (__tureen_names chat-roles)' -d 'A role whose model to use'
complete -c tureen -n '__tureen_at "run"' -l project -x -a '(__tureen_names projects)' -d 'The project the new session is made in'

# tureen search
complete -c tureen -n '__tureen_at "search"' -l count -x -d 'The most passages, from 1 to 20'
complete -c tureen -n '__tureen_at "search"' -l budget -x -d 'The most tokens, from 256 to 64000'
complete -c tureen -n '__tureen_at "search" 0' -a '(__tureen_names collections)'

# tureen settings
complete -c tureen -n '__tureen_at "settings"' -a list -d 'List the settings with their values'
complete -c tureen -n '__tureen_at "settings"' -a get -d 'Read one setting'
complete -c tureen -n '__tureen_at "settings"' -a model -d "Read a model's own settings, or set its context size or fallbacks"
complete -c tureen -n '__tureen_at "settings"' -a export -d 'Write the settings out as a JSON file'
complete -c tureen -n '__tureen_at "settings"' -a import -d 'Import settings from a file'
complete -c tureen -n '__tureen_at "settings list"' -l profile -x -a 'tab cli mcp agent' -d 'The values a profile gets'
complete -c tureen -n '__tureen_at "settings list"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "settings get"' -l profile -x -a 'tab cli mcp agent' -d 'The values a profile gets'
complete -c tureen -n '__tureen_at "settings get"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "settings get" 0' -a '(__tureen_names settings)'
complete -c tureen -n '__tureen_at "settings model"' -l host -x -a '(__tureen_names hosts)' -d "The model's host"
complete -c tureen -n '__tureen_at "settings model"' -l model -x -d 'The model'
complete -c tureen -n '__tureen_at "settings model"' -l context-size -x -a none -d 'Set its context size first, or none'
complete -c tureen -n '__tureen_at "settings model"' -l fallback -x -a none -d 'A model a gateway may ask in its place, or none'
complete -c tureen -n '__tureen_at "settings model"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "settings export"' -s o -l output -r -F -d 'A new file, or a folder'
complete -c tureen -n '__tureen_at "settings import"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "settings import" 0' -F

# tureen skills
complete -c tureen -n '__tureen_at "skills"' -a list -d 'List the skills'
complete -c tureen -n '__tureen_at "skills"' -a show -d 'Show a skill'
complete -c tureen -n '__tureen_at "skills"' -a on -d 'Switch a skill on'
complete -c tureen -n '__tureen_at "skills"' -a off -d 'Switch a skill off'
complete -c tureen -n '__tureen_at "skills"' -a add -d 'Add skills from a zip, a folder or GitHub'
complete -c tureen -n '__tureen_at "skills"' -a update -d 'Update a skill from GitHub'
complete -c tureen -n '__tureen_at "skills"' -a remove -d 'Remove a skill'
complete -c tureen -n '__tureen_at "skills"' -a check -d 'Check skills for updates'
complete -c tureen -n '__tureen_at "skills"' -a search -d 'Search SkillsMP for skills'
complete -c tureen -n '__tureen_at "skills list"' -l place -x -a 'library agents claude codex system folder builtin project' -d 'Only this place'
complete -c tureen -n '__tureen_at "skills list"' -l folder -x -a '(__fish_complete_directories)' -d 'Also the skills of the project in this folder'
complete -c tureen -n '__tureen_at "skills list"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "skills show"' -l place -x -a 'library agents claude codex system folder builtin project' -d 'Only this place'
complete -c tureen -n '__tureen_at "skills show"' -l folder -x -a '(__fish_complete_directories)' -d 'Also the skills of the project in this folder'
complete -c tureen -n '__tureen_at "skills show"' -l no-text -d 'Leave out the text of SKILL.md'
complete -c tureen -n '__tureen_at "skills show"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "skills show" 0' -a '(__tureen_names skills)'
complete -c tureen -n '__tureen_at "skills on"' -l place -x -a 'library agents claude codex system folder builtin' -d 'Only this place'
complete -c tureen -n '__tureen_at "skills on"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "skills on" 0' -a '(__tureen_names skills)'
complete -c tureen -n '__tureen_at "skills off"' -l place -x -a 'library agents claude codex system folder builtin' -d 'Only this place'
complete -c tureen -n '__tureen_at "skills off"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "skills off" 0' -a '(__tureen_names skills)'
complete -c tureen -n '__tureen_at "skills add"' -l from -x -a 'zip folder github' -d 'What the source is'
complete -c tureen -n '__tureen_at "skills add"' -l skill -x -d 'Only the skill of this name'
complete -c tureen -n '__tureen_at "skills add"' -l yes -d 'Install without asking, unless the check warns of a skill'
complete -c tureen -n '__tureen_at "skills add"' -l replace -d 'With --yes, also replace a skill of the same name'
complete -c tureen -n '__tureen_at "skills add"' -l no-text -d 'Leave out the text of SKILL.md'
complete -c tureen -n '__tureen_at "skills add"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "skills add" 0' -F
complete -c tureen -n '__tureen_at "skills update"' -l yes -d 'Install without asking, unless the check warns of a skill'
complete -c tureen -n '__tureen_at "skills update"' -l replace -d 'With --yes, also replace a skill changed on this computer'
complete -c tureen -n '__tureen_at "skills update"' -l no-text -d 'Leave out the text of SKILL.md'
complete -c tureen -n '__tureen_at "skills update"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "skills update" 0' -a '(__tureen_names library-skills)'
complete -c tureen -n '__tureen_at "skills remove"' -l yes -d 'Remove it without asking'
complete -c tureen -n '__tureen_at "skills remove"' -l delete -d 'Delete it for good where the trash does not take it'
complete -c tureen -n '__tureen_at "skills remove"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "skills remove" 0' -a '(__tureen_names library-skills)'
complete -c tureen -n '__tureen_at "skills check"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "skills check" +0' -a '(__tureen_names library-skills)'
complete -c tureen -n '__tureen_at "skills search"' -l sort -x -a 'stars recent' -d 'The order of the results'
complete -c tureen -n '__tureen_at "skills search"' -l page -x -d 'Which page of the results'
complete -c tureen -n '__tureen_at "skills search"' -l json -d 'Print the result as JSON'

# tureen tools
complete -c tureen -n '__tureen_at "tools"' -a list -d 'List the tools'
complete -c tureen -n '__tureen_at "tools"' -a call -d 'Call a tool by its name'
complete -c tureen -n '__tureen_at "tools list"' -l json -d 'Print the result as JSON'
complete -c tureen -n '__tureen_at "tools call"' -l args -x -a '(__tureen_argument_files)' -d 'The arguments: JSON, @FILE or -'
complete -c tureen -n '__tureen_at "tools call"' -s o -l output -r -F -d 'A file or a folder to write each file to'
complete -c tureen -n '__tureen_at "tools call"' -l folder -x -a '(__fish_complete_directories)' -d 'The granted folder the call works in'
complete -c tureen -n '__tureen_at "tools call"' -l allow-folder -x -a '(__fish_complete_directories)' -d 'A further granted folder the call may use'
complete -c tureen -n '__tureen_at "tools call" 0' -a '(__tureen_names tools)'
