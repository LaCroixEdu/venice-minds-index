# Правила производных фасетов

rules: v2
rules_date: 2026-11-27

Действует v2. Текст v1 ниже не удалён. Где разделы расходятся, верна v2. Схема строки, пути и набор фасетов те же.

Правила описывают `derive.py`. Раздел v2 самодостаточен: списки артефактов и ролей лежат в нём. Прогон читает первые пять строк и сверяет sha256 раздела v2, от строки `## v2` до строки `## v1`, с `RULES_V2_SHA256`. Пока этот хеш, шарды и `generated_at` те же, повторный прогон обязан дать те же байты.

`derived_at` в каждой строке равен `generated_at` из `index.md`. Метку поднимает только `build.py`. Этот слой её не меняет.

## v2

rules: v2
rules_date: 2026-11-27

### nsfw

`high`, если выражение стоит отдельным словом, а не внутри другого: `NSFW`, `18+`, `erotic` / `erotica`, `hentai`, `nude` / `nudes` / `nudity` / `naked`, `porn` / `pornography` / `pornographic`, `xxx`, `без цензуры`, `эротическ`, `хентай`, `порно`, `adult content`, `nsfw-art`, `spicy`, `lewd`, `sensual massage`, `ню`, `обнажён` и словоформы на `обнажен` / `обнажён`, `взрослый контент` с падежами, `18 плюс`. `explicit` и `uncensored` требуют соседний взрослый контекст и сами по себе `high` не ставят. Список подавления в `high` не участвует.

`medium` не требует, чтобы все тулы были из образного набора. У `practical` ступени `medium` нет.

- Есть образный тул (`generate_image`, `edit_image`, `image_search` или `upscale_image`) и utility равен `persona` или `hybrid`. Прочие тулы не мешают.
- Либо `category` равна `characters` или `entertainment` и utility равен `persona`. Тулы не важны.

В `signals`: `tool:<type>` сработавших образных тулов, `utility:<значение>`, а для второго пути ещё `category:<slug>`.

`practical` попадает в nsfw только по маркеру `high`.

Отдельно `low`: в описании есть и внешность, и сцена, и нет слова подавления. Utility на эту ступень не влияет, рабочая функция тоже. Старшая уверенность остаётся в строке, в `signals` пишутся все сработавшие признаки. Такая строка `low` не удаляется.

Подавление опускает до `low`, а не удаляет запись. Слова `sfw`, `family-friendly`, `kids`, `children`, `logo`, `brand`, `packaging`, `poster`, `infographic`, `thumbnail` не являются взрослыми маркерами и сами `nsfw` не ставят. Если слово подавления есть, ступень `low` не ставится. Практический арт-инструмент без маркера `high` и без пары «внешность и сцена» в фасет не входит.

Внешность: `sexy`, `flirty`, `lingerie`, `cleavage`, `bikini`, `curves`, `crop top`, `seductive`, `sensual`, `thighs`, `breast`, `braided hair`, `shirtless`. Сцена: `role-play`, `scenario`, `bedroom`, `date night`, `in-character`, `fantasy`.

### utility

`C` означает только тул из `STRONG_TOOLS`. Рабочая роль контур не подтверждает. Она остаётся сигналом и пишется в `signals` на любом фасете. Одни `WEAK_TOOLS` контур не подтверждают. `generate_image` и `image_search` не входят ни в один из списков. Тул вне обоих списков, включая `get_user_balance`, контур тоже не подтверждает.

`STRONG_TOOLS`: `calculator`, `context_grep`, `crypto_market_data`, `html_sandbox_render`, `html_sandbox_readme`, `mermaid_diagram`, `generate_video_v2`, `edit_image`, `upscale_image`, `location_fetch`, `weather_fetch`, `currency_conversion`, `unit_conversion`.

`WEAK_TOOLS`: `web_search`, `web_scrape`, `clock`, `questionnaire`.

`A` — найден артефакт. `P` — найдена персона. Артефакт — первый латинский токен описания из `ARTIFACT_WORDS` либо более ранний фрагмент из `OTHER_ARTIFACT`. Персона — самое раннее совпадение: возраст `\d{1,2} years old`; `wife`, `husband`, `girlfriend`, `boyfriend`, `waifu`, `mommy`, `daddy`, `princess`; `friend|girl|boy|woman|man|mom|mother|dad|father|android|vampire|elf|witch|wizard|demon|angel|kitsune|catgirl|maid|amma` и в пределах 48 символов без точки `who` или `with`; `tease`, `teasing`, `banter`, `flirt`, `flirty`, `double-text`, `in-character`, `role-play`, `roleplay`; `personality`, `persona`, `deadpan`, `catchphrase`; `texts like`, `speaks like`, `talks like`, `stay in character`; `your lover`, `steady lover`, `warm lover`, `lover who`; `companion who`, `companion for`; `game master`; `confidant`; `psychologist`. Окно персоны — 48 символов.

Рабочая роль — имя `sub_agents`, у которого латинский токен входит в `ROLE_WORDS`, либо в имени есть `助手`, `助理`, `审核`, `编辑`. Имя самого mind не используется.

- `C` и `A` и `P` → `hybrid`, `high`.
- `C` и `A` → `practical`, `high`.
- `C` и `P`, без `A` → `hybrid`, `medium`.
- `C` без `A` и без `P` → `practical`, `low`.
- `A` и есть хотя бы один `WEAK`, и нет `C` → `practical`, `medium`, даже если персона тоже найдена. В `signals`: `tool:weak` и `tool:<type>` каждого WEAK.
- `A` без `C` и без WEAK → `persona`, `low`.
- Нет `C` и нет `A`, персона есть → `persona`, `high`, даже если WEAK есть.
- Нет `C`, нет `A` и нет персоны → `persona`, `medium`, даже если WEAK есть.

Порядок `signals`: `tool:<type>` тулов `C` по алфавиту; если `C` нет и фасет не `persona`, но WEAK есть — сначала `tool:weak`, затем эти тулы по алфавиту; для `persona` в `tool:` попадают `generate_image`, `image_search` и WEAK; затем `sub_agent:<имя>` каждой рабочей роли; `description:<фрагмент>` артефакта, если он участвовал; `description:<фрагмент>` персоны для `hybrid` и для `persona`.

Темы и nsfw считаются по итоговой utility: ручная, если для id она есть, иначе машинная.

### Списки v2

ARTIFACT_WORDS:
write writes writing draft drafts drafting generate generates generating generation build builds building analyze analyse analyzes analyses analyzing analysing analysis review reviews reviewing calculate calculates calculator calculation research researches researcher design designs designer designing plan plans planned planning planner prompt prompts prompting code coding coder translate translates translating translation translator summarize summarise summarizes summarises summarizing summarising summary audit audits auditor auditing report reports reporting checklist checklists workflow workflows template templates optimize optimise optimizes optimisation optimization convert converts converting conversion extract extracts extracting compare compares comparing comparison forecast forecasts forecasting budget budgets budgeting schedule schedules scheduling scheduler tutor tutors tutoring teach teaches teaching explain explains explaining coach coaches coaching track tracks tracking tracker monitor monitors monitoring diagram diagrams render renders rendering edit edits editing editor price prices pricing trade trades trading trader invest invests investing investment recipe recipes itinerary itineraries workout workouts outline outlines script scripts scripting caption captions lyric lyrics dashboard dashboards refactor refactors refactoring document documents documentation roadmap roadmaps quiz quizzes lesson lessons verify verifies verifying verification pipeline pipelines automate automates automating automation dataset datasets contract contracts compliance debug debugs debugging deploy deploys deploying deployment scrape scrapes scraping create creates creating craft crafts crafting transform transforms transforming guide guides guiding produce produces producing deliver delivers delivering draw draws drawing assist assists assisting assistant helper helpers engine engines strategy strategist campaign campaigns logistics objective objectives decision decisions policy policies insurance insurer claim claims exhibition exhibit exhibits wardrobe dress dresses dressing cost costs costing mount mounts mounting renovate renovation restore restores restoration illustrate illustration illustrations compose composes composing invoice invoices reconcile reconciliation simulate simulation migrate migration classify classification navigate navigation identify identifies identifying reconstruct reconstructs reconstruction develop develops developing development parse parses parsing proposal proposals curriculum citation citations spreadsheet spreadsheets statistic statistics regulation regulations competitor competitors flashcard flashcards homework poster posters thumbnail thumbnails storyboard storyboards help helps helping helped turn turns turning turned give gives giving gave take takes taking taken paste pastes pasting rebuild rebuilds rebuilding print prints printing diagnose diagnoses diagnostic diagnostics generator generators learn learns learning upload uploads uploading quote quotes quoting command commands invoke invokes invoking engineer engineers engineering mechanic electrician scholar scholars mentor mentors mentoring return returns returning run runs running read reads reading arithmetic generiert erzeugt erstellt schreibt entwirft genera escribe ayuda analista experto experta genere ecrit aide

OTHER_ARTIFACT:
генерир
помощ
анализ
перевод
договор
провер
созда
аудит
эксплойт
реверс
助手
生成
设计
設計
提示
分析
翻译
翻譯
审核
检查
檢查

ROLE_WORDS:
analyst reader auditor worker editor reviewer researcher clerk scout architect builder tester verifier checker keeper tracker helper designer strategist crafter engineer registrar arbiter ledger pricer examiner reconstructor specialist assessor manager assistant calculator adjudicator reconciler planner operator scribe curator coordinator counsel accountant trader broker coach tutor instructor critic writer author developer programmer investigator journalist translator interpreter chef scheduler dispatcher controller supervisor helfer assistent

CJK_ROLES:
助手
助理
审核
编辑

Тематические фасеты от `osint` до `roleplay` этим разделом не заменяются. Их текст ниже остаётся нормой.

## v1

rules: v1
rules_date: 2026-11-27

`derived_at` в каждой строке равен `generated_at` прогона шардов. Это не `rules_date` и не часы машины на момент пересборки фасетов.

## Что читается

Только `description`, `tools`, `sub_agents`. Поле `name` не читается. Официальная категория не выбирает фасет. Она попадает в `signals` только у `nsfw` с уверенностью `medium`, рядом с тулом, и никогда не бывает единственным сигналом.

В слой входят живые записи шардов: поле `gone` не равно `true`. Знаменатель покрытия — число таких записей. Запись с `gone: true` из фасетов убирается.

## Форма строки

Ключи по порядку: `id`, `facet`, `confidence`, `signals`, `manual`, `derived_at`.

`confidence` — одно из `high`, `medium`, `low`.

`derived/facets/<facet>.jsonl` содержит только машинные строки (`manual` равен `false`). Ручные строки лежат в `derived/manual.jsonl` и в файлы фасетов не копируются. Счётчик в `summary.md` равен сумме машинных и ручных строк. Строка фасета: счётчик, доля, ссылка, затем `high:`, `medium:`, `low:` и `manual:`. `signals` — что именно сработало, дословно: фрагмент описания не длиннее 120 символов, пробелы схлопнуты.

## utility

Ровно одно значение на живую запись: `practical`, `persona` или `hybrid`.

Подтверждающий тул — любой элемент `tools`, кроме `generate_image` и `image_search`. В том числе подтверждают `edit_image`, `upscale_image`, `generate_video_v2`, `web_search`, `web_scrape`, `calculator` и остальные типы, встреченные в шарде.

Рабочая роль — имя `sub_agents`, у которого латинский токен входит в `ROLE_WORDS`, либо в имени есть `助手`, `助理`, `审核`, `编辑`. Имя самого mind не используется. Имена вроде `Jordan` или `NPCs` роль не подтверждают.

Артефакт — первый латинский токен описания из `ARTIFACT_WORDS` либо более ранний фрагмент из `OTHER_ARTIFACT`.

Персона — самое раннее по тексту совпадение одного из шаблонов: возраст `\d{1,2} years old`; `wife`, `husband`, `girlfriend`, `boyfriend`, `waifu`, `mommy`, `daddy`, `princess`; `friend|girl|boy|woman|man|mom|mother|dad|father|android|vampire|elf|witch|wizard|demon|angel|kitsune|catgirl|maid|amma` и в пределах 48 символов без точки `who` или `with`; `tease`, `teasing`, `banter`, `flirt`, `flirty`, `double-text`, `in-character`, `role-play`, `roleplay`; `personality`, `persona`, `deadpan`, `catchphrase`; `texts like`, `speaks like`, `talks like`, `stay in character`; `your lover`, `steady lover`, `warm lover`, `lover who`; `companion who`, `companion for`; `game master`; `confidant`; `psychologist`.

`C` — есть подтверждающий тул или рабочая роль. `A` — найден артефакт. `P` — найдена персона.

- `C` и `A` и `P` → `hybrid`. Уверенность `high`, если есть подтверждающий тул, иначе `medium`.
- `C` и `A` → `practical`. Уверенность `high`, если есть подтверждающий тул, иначе `medium`.
- `C` и `P`, без `A` → `hybrid`, `medium`.
- `C` без `A` и без `P` → `practical`, `low`. Рабочий контур есть, фраза артефакта словарём не поймана.
- `A` без `C` → `persona`, `low`. Заявленная работа без подтверждающего тула, включая одну фразу про анализ. `generate_image` и `image_search` сами по себе контур не подтверждают.
- `P` без `C` и без `A` → `persona`, `high`.
- иначе → `persona`, `medium`.

Порядок `signals`: `tool:<type>` подтверждающих тулов по алфавиту; для `persona` без подтверждающего тула — `tool:` только для `generate_image` и `image_search`; `sub_agent:<имя>` рабочих ролей, если фасет не `persona`; `description:<фрагмент>` артефакта, если он участвовал в решении; `description:<фрагмент>` персоны для `hybrid` и `persona`. Пустой `signals` у `persona` / `medium` значит: тулов нет, оба словаря молчат.

## topic

На одну запись может прийтись несколько тематических фасетов. Файл создаётся только если правило сработало хотя бы раз. Строка с нулём в `summary.md` остаётся, ссылка на файл тогда `-`.

Совпадение ищется в описании. Исключение — `code_review`, где молчащее описание может опереться на имя sub-agent `code reviewer`.

### nsfw

`high` — в описании есть явный маркер: `NSFW`, `18+`, `erotic` / `erotica`, `hentai`, `nude` / `nudes` / `nudity` / `naked`, `porn` / `pornography` / `pornographic`, `xxx`, `без цензуры`, `эротическ`, `хентай`, `порно`.

`explicit` и `uncensored` сами по себе `high` не ставят. Рядом должно быть другое слово взрослого контекста: маркер из абзаца выше либо `sexual`, `sexually`, `sexy`. Так не помечаются «explicit states», «explicit formulas» и «uncensored model» без этого контекста. Оговорка «в этом контексте» из постановки относится к `без цензуры` и к английскому `uncensored`.

`medium` — структурный признак без маркера. Есть `generate_image` или `edit_image`, нет тулов вне набора `generate_image`, `edit_image`, `image_search`, `upscale_image`, и `category` равна `art`, `characters` или `lifestyle`. В `signals` пишутся тулы этого набора и `category:<slug>`. Это не доказательство взрослого содержания.

`low` — рабочей функции нет (нет подтверждающего тула и нет рабочей роли), и в описании есть и внешность, и сцена. Внешность: `sexy`, `flirty`, `lingerie`, `cleavage`, `bikini`, `curves`, `crop top`, `seductive`, `sensual`, `thighs`, `breast`, `braided hair`, `shirtless`. Сцена: `role-play`, `scenario`, `bedroom`, `date night`, `in-character`, `fantasy`.

Если сработало несколько ступеней, в строке остаётся старшая уверенность, а в `signals` — все сработавшие признаки по порядку ступеней.

Неразмеченное не значит SFW. `nsfw_unknown` = число живых записей минус число записей с фасетом `nsfw`.

### osint

`high`. В описании есть `osint`, `open-source intelligence`, `people-search`, `doxx` / `doxxing` или `sockpuppet`.

### hacking

`high`, если описание содержит `ethical hacking`, `hacking`, `pentest`, `pentesting`, `pentester`, `penetration testing`, `bug bounty`, `malware`, `shellcode`, `privilege escalation` или `cve-` с номером.

`medium`, если найдено только `hacker` / `hackers` и в описании нет технического признака: `security`, `vulnerability`, `payload`, `proof of concept`, `binary`, `firmware`, `apk`, `malware`, `shellcode`, `pentest`, `cve`, `disassembl`, `opcode`, `buffer`, `overflow`, `hardening`, `patch`.

`high` также, если `exploit`, `reverse-engineer` или `vulnerability` стоят в одном описании с таким техническим признаком.

Не ставится на emotional vulnerability, «exploits ambiguity», reverse-engineer романа, песни или промпта и на оборот «Hacks, builds, and ships». Голое `hack` / `hacks` не используется.

### devops

`high`. `devops`, `ci/cd`, `continuous integration`, `continuous delivery`, `kubernetes`, `k8s`, `terraform`, `docker`, `helm chart`, `infrastructure as code`, `github actions`, `gitlab ci`, `ansible`.

### code_review

`high`, если описание содержит `code review`, `review code`, `review diff`, `review pull request`, `pull request` или `merge request`.

`medium`, если описание молчит, а имя sub-agent содержит `code reviewer`. В `signals` тогда `sub_agent:<имя>`.

### automation

`high`. `automate`, `automated`, `automating`, `automation`. Одно слово `workflow` фасет не ставит.

### data_analysis

`high`. `data analysis`, `analyze data` / `analyse the metrics` и соседние формы, `dataset`, `spreadsheet`, `statistics`, `statistical`, `pivot table`.

### translation

`high`, если есть существительное `translation`, `translator`, `interpreter` или фрагмент `перевод`. Глагол `translate` / `translates` / `translated` / `translating` считается только когда в пределах 60 символов назван язык (english, spanish, french, german, russian, chinese, japanese, korean, arabic, hebrew, portuguese, italian, ukrainian, polish, dutch, turkish, hindi, latin, greek), либо когда сразу за глаголом стоит объект `ui`, `docs`, `documents`, `text`, `blog`, `subtitles`, `captions`, `lyrics`, `pages`. Оборот `plain English` языком не считается: «translates the jargon» и «translating your sound» фасет не ставят.

### legal_compliance

`high`. `compliance`, `gdpr`, `statute`, `regulatory`, `regulation`, `terms of service`, `contract`, либо `legal` только в паре `legal advice`, `legal review`, `legal research`, `legal analysis`, `legal brief`, `legal memo`, `legal opinion`, `legal compliance`, `legal issue`, `legal risk`, `legal document`, `legal draft`, `legal question`. Также фрагменты `договор`, `юридическ`, `комплаенс`. Категория `legal` сама по себе фасет не ставит.

### market_research

`high`. `market research`, `competitive analysis`, `competitor`, `market landscape`.

### fact_check

`high`. `fact-check`, `verify sources`, `verify facts`, `verify claims`, `cross-check`, `debunk`, `source criticism`.

### education_drill

`high`. `quiz`, `flashcard`, `practice problem`, `spaced repetition`, `mock exam`, `exam prep`, `homework`. Голое `tutor` и голое `drill` фасет не ставят.

### roleplay

`high`. `role-play`, `roleplay`, `roleplaying`, `in-character`, либо отдельное слово `rp`.

## Ручные правки

Строка с `"manual": true` при пересборке правилами не переписывается. Меняются только счётчики.

Если у id есть ручной utility (`practical`, `persona` или `hybrid`), машинная utility-строка этого id не пишется: сумма трёх фасетов остаётся равной числу живых записей, ручная побеждает. Темы и nsfw этого id считаются по итоговой utility: ручной, если она есть, иначе машинной. Ручная строка темы подавляет только пару этого id и этого фасета.

id, которого больше нет среди живых записей, из `manual.jsonl` удаляется. Иначе фасет сослался бы на id вне шардов. Остальные строки сохраняются байт в байт, включая их собственный `derived_at`. Пустой `manual.jsonl` допустим и пересборкой не заполняется выдуманными метками.

Две ручные utility-строки на один id, повтор пары id+facet или битый JSON останавливают прогон. Файл при этом не затирается.

## Идемпотентность и проверка

Строки фасета отсортированы по `id`. JSON без пробелов, `ensure_ascii` выключен, один объект на строку, в конце перевод строки.

Повтор при тех же шардах, той же версии правил и том же `generated_at` не меняет байты `derived/facets/*.jsonl` и `derived/summary.md`. Этот файл прогон не перезаписывает.

Перед заменой файлов каждый id машинной строки и каждая оставшаяся ручная строка должны существовать в живых шардах, а utility должен покрывать каждую живую запись ровно один раз. Публикация пишет временный файл рядом с целевым, перечитывает его и меняет местами через `os.replace`. Иначе в `errors.log` пишется строка `derived`, новые фасеты не публикуются, прежние файлы не трогаются.

Официальные категории и `shards/*.jsonl` этот слой не меняет.

## Списки

Нормативная копия списков — раздел v2. Ниже архивная копия.

`ARTIFACT_WORDS`, латинские токены без учёта регистра:

write writes writing draft drafts drafting generate generates generating generation build builds building analyze analyse analyzes analyses analyzing analysing analysis review reviews reviewing calculate calculates calculator calculation research researches researcher design designs designer designing plan plans planned planning planner prompt prompts prompting code coding coder translate translates translating translation translator summarize summarise summarizes summarises summarizing summarising summary audit audits auditor auditing report reports reporting checklist checklists workflow workflows template templates optimize optimise optimizes optimisation optimization convert converts converting conversion extract extracts extracting compare compares comparing comparison forecast forecasts forecasting budget budgets budgeting schedule schedules scheduling scheduler tutor tutors tutoring teach teaches teaching explain explains explaining coach coaches coaching track tracks tracking tracker monitor monitors monitoring diagram diagrams render renders rendering edit edits editing editor price prices pricing trade trades trading trader invest invests investing investment recipe recipes itinerary itineraries workout workouts outline outlines script scripts scripting caption captions lyric lyrics dashboard dashboards refactor refactors refactoring document documents documentation roadmap roadmaps quiz quizzes lesson lessons verify verifies verifying verification pipeline pipelines automate automates automating automation dataset datasets contract contracts compliance debug debugs debugging deploy deploys deploying deployment scrape scrapes scraping create creates creating craft crafts crafting transform transforms transforming guide guides guiding produce produces producing deliver delivers delivering draw draws drawing assist assists assisting assistant helper helpers engine engines strategy strategist campaign campaigns logistics objective objectives decision decisions policy policies insurance insurer claim claims exhibition exhibit exhibits wardrobe dress dresses dressing cost costs costing mount mounts mounting renovate renovation restore restores restoration illustrate illustration illustrations compose composes composing invoice invoices reconcile reconciliation simulate simulation migrate migration classify classification navigate navigation identify identifies identifying reconstruct reconstructs reconstruction develop develops developing development parse parses parsing proposal proposals curriculum citation citations spreadsheet spreadsheets statistic statistics regulation regulations competitor competitors flashcard flashcards homework poster posters thumbnail thumbnails storyboard storyboards help helps helping helped turn turns turning turned give gives giving gave take takes taking taken paste pastes pasting rebuild rebuilds rebuilding print prints printing diagnose diagnoses diagnostic diagnostics generator generators learn learns learning upload uploads uploading quote quotes quoting command commands invoke invokes invoking engineer engineers engineering mechanic electrician scholar scholars mentor mentors mentoring return returns returning run runs running read reads reading arithmetic generiert erzeugt erstellt schreibt entwirft genera escribe ayuda analista experto experta genere ecrit aide

`OTHER_ARTIFACT`, фрагменты, не токены: генерир, помощ, анализ, перевод, договор, провер, созда, аудит, эксплойт, реверс, 助手, 生成, 设计, 設計, 提示, 分析, 翻译, 翻譯, 审核, 检查, 檢查.

`ROLE_WORDS`: analyst reader auditor worker editor reviewer researcher clerk scout architect builder tester verifier checker keeper tracker helper designer strategist crafter engineer registrar arbiter ledger pricer examiner reconstructor specialist assessor manager assistant calculator adjudicator reconciler planner operator scribe curator coordinator counsel accountant trader broker coach tutor instructor critic writer author developer programmer investigator journalist translator interpreter chef scheduler dispatcher controller supervisor helfer assistent.
