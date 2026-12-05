<template>
  <v-container fluid>
    <v-row justify="center">
      <v-col cols="12" md="11" lg="10">
        <v-card variant="outlined">
          <v-card-title class="d-flex align-center pa-4 pb-2">
            <v-icon class="mr-2">mdi-tune-variant</v-icon>
            Configuration
            <v-spacer />
            <v-chip v-if="dirtyCount > 0" size="small" color="warning" variant="tonal" class="mr-3">
              {{ dirtyCount }} unsaved section{{ dirtyCount > 1 ? 's' : '' }}
            </v-chip>
            <v-btn size="small" variant="text" :disabled="busy" @click="loadConfig">
              <v-icon start>mdi-refresh</v-icon>
              重新读取
            </v-btn>
          </v-card-title>

          <v-card-text>
            <v-alert v-if="msg" :type="msgType" variant="tonal" density="compact" closable class="mb-3" @click:close="msg = ''">
              {{ msg }}
            </v-alert>
            <v-progress-linear v-if="busy" indeterminate class="mb-2" />

            <template v-if="cfg">
              <v-row no-gutters>
                <v-col cols="12" sm="3" md="2" class="pr-sm-2">
                  <v-tabs v-model="tab" direction="vertical" density="comfortable" slider-size="0">
                    <v-tab value="services" :prepend-icon="dirty.has('server') ? 'mdi-circle-medium' : ''">Services</v-tab>
                    <v-tab value="neuro" :prepend-icon="dirty.has('neuro_sama') ? 'mdi-circle-medium' : ''">Neuro Sama</v-tab>
                    <v-tab value="stream" :prepend-icon="dirty.has('stream') ? 'mdi-circle-medium' : ''">Stream</v-tab>
                    <v-tab value="vedal" :prepend-icon="dirty.has('vedal') ? 'mdi-circle-medium' : ''">Vedal</v-tab>
                    <v-tab value="advanced">Advanced</v-tab>
                  </v-tabs>
                </v-col>

                <v-col cols="12" sm="9" md="10">
                  <v-window v-model="tab" class="pl-sm-4">
                    <!-- ================= Services ================= -->
                    <v-window-item value="services">
                      <v-card
                        v-for="kind in (['llm', 'tts'] as const)"
                        :key="kind"
                        variant="tonal"
                        class="mb-4"
                      >
                        <v-card-title class="d-flex align-center text-body-1 pt-3">
                          <v-icon start size="small" :icon="kind === 'llm' ? 'mdi-brain' : 'mdi-volume-high'" />
                          {{ kind === 'llm' ? 'LLM Services' : 'TTS Services' }}
                          <v-spacer />
                          <v-btn size="small" variant="flat" color="primary" @click="openServiceDialog(kind, null)">
                            <v-icon start size="small">mdi-plus</v-icon>
                            添加
                          </v-btn>
                        </v-card-title>
                        <v-card-text class="pt-0">
                          <div v-if="!serviceIds(kind).length" class="text-caption text-medium-emphasis py-2">
                            {{ kind === 'llm' ? '暂无 LLM 服务，添加后可在 Neuro Sama / Chatbot 处引用。' : '暂无 TTS 服务；neuro_sama.tts 可先用内置 "null"（虚拟 TTS）。' }}
                          </div>
                          <v-list v-else lines="two" density="compact">
                            <v-list-item v-for="sid in serviceIds(kind)" :key="sid">
                              <template #prepend>
                                <v-icon :icon="kind === 'llm' ? 'mdi-open-in-app' : 'mdi-microsoft'" />
                              </template>
                              <v-list-item-title>
                                {{ serviceEntry(kind, sid).display_name || sid }}
                                <v-chip size="x-small" variant="outlined" class="ml-1 font-weight-regular">{{ sid }}</v-chip>
                              </v-list-item-title>
                              <v-list-item-subtitle>
                                <template v-if="kind === 'llm'">
                                  {{ serviceEntry(kind, sid).api_model_name || '?' }} @ {{ shortUrl(serviceEntry(kind, sid).api_base_url) }}
                                  · timeout {{ serviceEntry(kind, sid).timeout ?? 60 }}s
                                </template>
                                <template v-else>
                                  {{ serviceEntry(kind, sid).type }} · region {{ serviceEntry(kind, sid).azure_tts_region || '?' }}
                                </template>
                                <template v-if="usedBy(kind, sid).length">
                                  <span class="text-orange-darken-2"> · 引用：{{ usedBy(kind, sid).join('、') }}</span>
                                </template>
                              </v-list-item-subtitle>
                              <template #append>
                                <v-btn icon="mdi-pencil-outline" size="small" variant="text" @click="openServiceDialog(kind, sid)" />
                                <v-btn icon="mdi-delete-outline" size="small" variant="text" color="error" @click="confirmDeleteService(kind, sid)" />
                              </template>
                            </v-list-item>
                          </v-list>
                        </v-card-text>
                      </v-card>
                    </v-window-item>

                    <!-- ================= Neuro Sama ================= -->
                    <v-window-item value="neuro">
                      <v-row dense>
                        <v-col cols="12" sm="6">
                          <v-select
                            v-model="cfg.neuro_sama.model"
                            :items="llmItems"
                            label="Model（引用的 LLM 服务）"
                            variant="outlined" density="compact"
                          >
                            <template #item="{ item, props: p }">
                              <v-list-item v-bind="p" :title="item.raw.title" :subtitle="item.raw.subtitle" />
                            </template>
                          </v-select>
                        </v-col>
                        <v-col cols="12" sm="6">
                          <v-select
                            v-model="cfg.neuro_sama.tts"
                            :items="ttsItems"
                            item-title="title" item-value="value"
                            label="TTS（空=关闭 / null=虚拟 TTS / 注册服务）"
                            variant="outlined" density="compact"
                          />
                        </v-col>
                        <v-col cols="12">
                          <v-alert type="info" variant="tonal" density="compact" class="mb-1">
                            <div class="d-flex align-center flex-wrap ga-2">
                              <span>
                                System prompt 与 Core Memory 已移至数据库（仅人工编辑），不再放在 config 中。
                              </span>
                              <v-spacer />
                              <v-btn size="small" variant="text" color="primary" to="/neuro-sama-persona">
                                打开 Persona
                              </v-btn>
                            </div>
                          </v-alert>
                        </v-col>
                        <v-col cols="6" sm="3"><v-text-field v-model.number="cfg.neuro_sama.max_steps" label="Max steps" type="number" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="3"><v-text-field v-model.number="cfg.neuro_sama.max_context_messages" label="Max context messages" type="number" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="3"><v-text-field v-model.number="cfg.neuro_sama.tool_timeout" label="Tool timeout (s)" type="number" step="any" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="3"><v-text-field v-model.number="cfg.neuro_sama.memory_char_limit" label="Memory char limit" type="number" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="3"><v-text-field v-model.number="cfg.neuro_sama.caption_hide_ms" label="Caption hide (ms)" type="number" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="3"><v-text-field v-model.number="cfg.neuro_sama.caption_step_gap_ms" label="Caption step gap (ms)" type="number" variant="outlined" density="compact" /></v-col>
                        <v-col cols="12" sm="4"><v-text-field v-model="cfg.neuro_sama.host" label="Host（改后需重启）" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="4"><v-text-field v-model.number="cfg.neuro_sama.port" label="Port（改后需重启）" type="number" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="4"><v-text-field v-model="cfg.neuro_sama.external_url" label="External URL（可选）" variant="outlined" density="compact" /></v-col>
                        <v-col cols="12" sm="4">
                          <v-select v-model="cfg.neuro_sama.log_level" :items="logLevels" label="Log level" variant="outlined" density="compact" />
                          <div class="text-caption text-medium-emphasis">debug 时才显示 uvicorn 的 HTTP 请求日志</div>
                        </v-col>
                      </v-row>
                    </v-window-item>

                    <!-- ================= Stream ================= -->
                    <v-window-item value="stream">
                      <v-row dense>
                        <v-col cols="12" sm="4"><v-text-field v-model="cfg.stream.host" label="Host（改后需重启）" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="4"><v-text-field v-model.number="cfg.stream.port" label="Port（改后需重启）" type="number" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="4"><v-text-field v-model="cfg.stream.external_url" label="External URL（可选）" variant="outlined" density="compact" /></v-col>
                        <v-col cols="12" sm="6"><v-text-field v-model="cfg.stream.neuro_url" label="Neuro URL（留空 = 按 neuro_sama schema 自动）" variant="outlined" density="compact" /></v-col>
                        <v-col cols="12" sm="6"><v-text-field v-model="cfg.stream.channel" label="Channel 标识" variant="outlined" density="compact" /></v-col>
                        <v-col cols="12" sm="4">
                          <v-select v-model="cfg.stream.log_level" :items="logLevels" label="Log level" variant="outlined" density="compact" />
                          <div class="text-caption text-medium-emphasis">debug 时才显示 uvicorn 的 HTTP 请求日志</div>
                        </v-col>
                        <v-col cols="12">
                          <v-textarea v-model="cfg.stream.scene_context" label="Scene context（每轮注入的场景描述）" variant="outlined" density="compact" rows="2" auto-grow />
                        </v-col>
                        <v-col cols="6" sm="4"><v-text-field v-model.number="cfg.stream.messages_per_round" label="Messages / round" type="number" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="4"><v-text-field v-model.number="cfg.stream.speech_cooldown_ms" label="Speech cooldown (ms，字幕停留 / 下一轮等待)" type="number" variant="outlined" density="compact" /></v-col>
                        <v-col cols="12" sm="4">
                          <v-switch
                            v-model="cfg.stream.game_tool_wait_speech"
                            label="Game 工具等语音播完再执行"
                            hide-details density="compact" inset color="primary" class="mt-0"
                          />
                        </v-col>
                        <v-col cols="12" sm="4">
                          <v-select
                            v-model="cfg.stream.empty_queue_behavior"
                            :items="['placeholder', 'silent']"
                            label="空队列行为" variant="outlined" density="compact"
                          />
                        </v-col>
                        <v-col cols="12">
                          <v-textarea v-model="cfg.stream.placeholder_message" label="Placeholder message（空队列时作为 {{ '{{chat_messages}}' }} 的内容）" variant="outlined" density="compact" rows="1" auto-grow />
                        </v-col>
                        <v-col cols="12" sm="6"><v-text-field v-model="cfg.stream.default_title" label="默认直播标题（开播初值）" variant="outlined" density="compact" /></v-col>
                        <v-col cols="12" sm="6"><v-text-field v-model="cfg.stream.default_category" label="默认分区（开播初值）" variant="outlined" density="compact" /></v-col>
                        <v-col cols="12">
                          <div class="text-caption text-medium-emphasis mb-1">默认标签（开播初值，Twitch tags）</div>
                          <TagInput v-model="cfg.stream.default_tags" />
                        </v-col>
                      </v-row>

                      <v-card variant="tonal" class="mt-2">
                        <v-card-title class="text-body-1 py-2 d-flex align-center">
                          Chatbot（模拟观众弹幕）
                          <v-spacer />
                          <v-switch v-model="cfg.stream.chatbot.enabled" hide-details density="compact" inset color="primary" class="mt-0" />
                        </v-card-title>
                        <v-card-text class="pt-0">
                          <v-row dense>
                            <v-col cols="12" sm="6">
                              <v-select
                                v-model="cfg.stream.chatbot.model"
                                :items="llmItems"
                                label="Model（引用的 LLM 服务）"
                                variant="outlined" density="compact"
                              >
                                <template #item="{ item, props: p }">
                                  <v-list-item v-bind="p" :title="item.raw.title" :subtitle="item.raw.subtitle" />
                                </template>
                              </v-select>
                            </v-col>
                            <v-col cols="6" sm="2"><v-text-field v-model.number="cfg.stream.chatbot.interval_s" label="Interval (s)" type="number" step="any" variant="outlined" density="compact" /></v-col>
                            <v-col cols="6" sm="2"><v-text-field v-model.number="cfg.stream.chatbot.count" label="每次条数" type="number" variant="outlined" density="compact" /></v-col>
                            <v-col cols="6" sm="2"><v-text-field v-model.number="cfg.stream.chatbot.max_concurrent" label="并发上限" type="number" variant="outlined" density="compact" /></v-col>
                            <v-col cols="6" sm="2"><v-text-field v-model.number="cfg.stream.chatbot.interval_jitter" label="间隔抖动" type="number" step="0.05" variant="outlined" density="compact" /></v-col>
                            <v-col cols="12">
                              <v-alert type="info" variant="tonal" density="compact">
                                <div class="d-flex align-center flex-wrap ga-2">
                                  <span>
                                    Chatbot 的 prompt 与 core memory 已移至数据库（仅人工编辑）；
                                    并发调度按 interval_s 排程，响应慢不会拖慢节奏。
                                  </span>
                                  <v-spacer />
                                  <v-btn size="small" variant="text" color="primary" to="/stream-chatbot">
                                    打开 Chatbot 人设
                                  </v-btn>
                                  <v-btn size="small" variant="text" to="/stream-templates">
                                    消息模板
                                  </v-btn>
                                </div>
                              </v-alert>
                            </v-col>
                          </v-row>
                        </v-card-text>
                      </v-card>

                      <v-card variant="tonal" class="mt-2">
                        <v-card-title class="text-body-1 py-2 d-flex align-center">
                          Chess（Lichess Bot API）
                          <v-spacer />
                          <v-switch v-model="cfg.stream.chess.enabled" hide-details density="compact" inset color="primary" class="mt-0" />
                        </v-card-title>
                        <v-card-text class="pt-0">
                          <v-row dense>
                            <v-col cols="12" sm="6">
                              <v-text-field
                                v-model="cfg.stream.chess.token"
                                label="Lichess bot token（bot:play）"
                                type="password"
                                variant="outlined" density="compact"
                              />
                            </v-col>
                            <v-col cols="12" sm="6">
                              <v-text-field v-model="cfg.stream.chess.base_url" label="Base URL" variant="outlined" density="compact" />
                            </v-col>
                            <v-col cols="6" sm="3"><v-text-field v-model.number="cfg.stream.chess.ai_level" label="AI level (1-8)" type="number" min="1" max="8" variant="outlined" density="compact" /></v-col>
                            <v-col cols="6" sm="3"><v-text-field v-model.number="cfg.stream.chess.clock_limit" label="Clock limit (s)" type="number" variant="outlined" density="compact" /></v-col>
                            <v-col cols="6" sm="3"><v-text-field v-model.number="cfg.stream.chess.clock_increment" label="Increment (s)" type="number" variant="outlined" density="compact" /></v-col>
                            <v-col cols="6" sm="3">
                              <v-select
                                v-model="cfg.stream.chess.color"
                                :items="['white', 'black', 'random']"
                                label="Neuro color" variant="outlined" density="compact"
                              />
                            </v-col>
                            <v-col cols="12">
                              <v-alert type="info" variant="tonal" density="compact">
                                Chess 画面当前是黑色占位元素；对局通过 Lichess 官方 Bot API 在线进行。
                                token 需要来自已升级为 BOT 的账号，并勾选 bot:play。
                              </v-alert>
                            </v-col>
                          </v-row>
                        </v-card-text>
                      </v-card>
                    </v-window-item>

                    <!-- ================= Vedal ================= -->
                    <v-window-item value="vedal">
                      <v-row dense>
                        <v-col cols="12" sm="5"><v-text-field v-model="cfg.vedal.host" label="Host（改后需重启 vedal）" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="3"><v-text-field v-model.number="cfg.vedal.port" label="Port（改后需重启 vedal）" type="number" variant="outlined" density="compact" /></v-col>
                        <v-col cols="6" sm="4"><v-text-field v-model="cfg.vedal.external_url" label="External URL（可选）" variant="outlined" density="compact" /></v-col>
                        <v-col cols="12" sm="4">
                          <v-select v-model="cfg.vedal.log_level" :items="logLevels" label="Log level" variant="outlined" density="compact" />
                          <div class="text-caption text-medium-emphasis">debug 时才显示 uvicorn 的 HTTP 请求日志</div>
                        </v-col>
                        <v-col cols="12" sm="8">
                          <v-text-field
                            v-model="cfg.vedal.auth_key"
                            label="Auth key（缺失 = 未初始化 / 空 = 关闭 / 非空 = 启用）"
                            :type="showAuthKey ? 'text' : 'password'"
                            :append-icon="showAuthKey ? 'mdi-eye-off' : 'mdi-eye'"
                            @click:append="showAuthKey = !showAuthKey"
                            variant="outlined"
                            density="compact"
                            hint="三态：键缺失 = 未初始化（进入设置向导，管理面全锁）；空串 = 已初始化且显式关闭鉴权；非空 = 启用。保存即生效；轮换后旧 key 与旧会话立即失效（在线 SSE 除外）。"
                            persistent-hint
                          />
                        </v-col>
                        <v-col cols="12" sm="4" class="d-flex align-start flex-column ga-2">
                          <v-btn variant="tonal" prepend-icon="mdi-key-plus" @click="genAuthKey">生成</v-btn>
                          <v-btn
                            variant="text"
                            color="error"
                            prepend-icon="mdi-lock-reset"
                            @click="resetDialog = true"
                          >
                            清除密钥并重新进入初始化
                          </v-btn>
                        </v-col>
                      </v-row>
                      <div class="text-caption text-medium-emphasis mt-2">
                        vedal 是 dashboard 与 OBS 的唯一入口（模块代理 / 静态托管均经此转发）。
                      </div>
                    </v-window-item>

                    <!-- ================= Advanced ================= -->
                    <v-window-item value="advanced">
                      <div v-if="!extraSchemas.length" class="text-caption text-medium-emphasis py-2">
                        全部配置已由上方表单接管（Services = server schema）。未来出现的新模块 schema 会在此处提供 JSON 编辑器。
                      </div>
                      <div v-for="name in extraSchemas" :key="name" class="mb-4">
                        <div class="text-subtitle-2 mb-1">{{ name }}</div>
                        <v-textarea
                          :model-value="extraRaw[name]"
                          variant="outlined" density="compact" auto-grow rows="8" class="font-mono"
                          :error-messages="extraErrors[name] || []"
                          @update:model-value="(v: any) => onExtraInput(name, String(v ?? ''))"
                        />
                      </div>
                    </v-window-item>
                  </v-window>
                </v-col>
              </v-row>
            </template>

            <v-alert v-else-if="!busy" type="warning" variant="tonal">配置未加载。点击"重新读取"。</v-alert>
          </v-card-text>

          <v-divider />
          <div class="d-flex align-center pa-3">
            <span v-if="dirtyCount" class="text-caption text-warning text-medium-emphasis">
              有 {{ dirtyCount }} 个部分未保存
            </span>
            <v-spacer />
            <v-btn color="success" :disabled="!dirtyCount || busy" @click="save">
              <v-icon left>mdi-content-save</v-icon>
              保存并重载
            </v-btn>
            <v-btn color="warning" variant="text" class="ml-2" :disabled="busy" @click="discard">
              <v-icon left>mdi-undo</v-icon>
              放弃更改
            </v-btn>
            <v-btn variant="text" class="ml-2" :disabled="busy" @click="reloadAll">
              <v-icon left>mdi-restart</v-icon>
              重载所有
            </v-btn>
          </div>
        </v-card>
      </v-col>
    </v-row>

    <!-- ============ 服务编辑对话框 ============ -->
    <v-dialog v-model="svcDialog" max-width="560" persistent>
      <v-card v-if="svcDraft">
        <v-card-title>{{ svcEditing ? '编辑' : '添加' }} {{ svcKind === 'llm' ? 'LLM' : 'TTS' }} 服务</v-card-title>
        <v-card-text>
          <v-row dense>
            <v-col cols="12" sm="6">
              <v-text-field
                v-model="svcDraft.id" label="Service ID（引用键）" variant="outlined" density="compact"
                :disabled="!!svcEditing" :rules="[idRule]"
                :hint="svcEditing ? '' : '由 Display name 自动生成，可手动修改'"
                :persistent-hint="!svcEditing"
                @update:model-value="svcIdAuto = !String($event ?? '').trim()"
              />
            </v-col>
            <v-col cols="12" sm="6">
              <v-text-field
                v-model="svcDraft.display_name" label="Display name" variant="outlined" density="compact"
                @update:model-value="onDisplayNameInput"
              />
            </v-col>
            <template v-if="svcKind === 'llm'">
              <v-col cols="12"><v-text-field v-model="svcDraft.api_base_url" label="API base URL（如 https://api.example.com/v1）" variant="outlined" density="compact" /></v-col>
              <v-col cols="12" sm="7">
                <v-text-field
                  v-model="svcDraft.api_key" label="API key" variant="outlined" density="compact"
                  :type="svcDraft.showKey ? 'text' : 'password'" :append-icon="svcDraft.showKey ? 'mdi-eye-off' : 'mdi-eye'"
                  @click:append="svcDraft.showKey = !svcDraft.showKey"
                />
              </v-col>
              <v-col cols="12" sm="5"><v-text-field v-model="svcDraft.api_model_name" label="API model name" variant="outlined" density="compact" /></v-col>
              <v-col cols="12">
                <v-textarea
                  v-model="svcDraft.extraRaw" label="Extra body（JSON，随请求体下发；如 {&quot;thinking&quot;: {&quot;type&quot;: &quot;disabled&quot;}}）"
                  variant="outlined" density="compact" rows="3" auto-grow class="font-mono"
                  :error-messages="svcDraft.extraError ? [svcDraft.extraError] : []"
                />
              </v-col>
              <v-col cols="12" sm="4"><v-text-field v-model.number="svcDraft.timeout" label="Timeout (s)" type="number" step="any" variant="outlined" density="compact" /></v-col>
            </template>
            <template v-else>
              <v-col cols="12" sm="6">
                <v-select v-model="svcDraft.type" :items="['azure_tts']" label="Type" variant="outlined" density="compact" />
              </v-col>
              <v-col cols="12" sm="6">
                <v-select
                  v-if="!regionCustom"
                  :model-value="svcDraft.azure_tts_region || null"
                  :items="regionItems"
                  item-title="title"
                  item-value="value"
                  label="Azure region"
                  variant="outlined"
                  density="compact"
                  @update:model-value="onRegionSelect"
                />
                <v-text-field
                  v-else
                  v-model="svcDraft.azure_tts_region"
                  label="Azure region（自定义）"
                  placeholder="如 southeastasia"
                  variant="outlined"
                  density="compact"
                  append-icon="mdi-format-list-bulleted"
                  title="返回常用列表"
                  @click:append="regionCustom = false"
                />
              </v-col>
              <v-col cols="12">
                <v-text-field
                  v-model="svcDraft.azure_tts_key" label="Azure subscription key" variant="outlined" density="compact"
                  :type="svcDraft.showKey ? 'text' : 'password'" :append-icon="svcDraft.showKey ? 'mdi-eye-off' : 'mdi-eye'"
                  @click:append="svcDraft.showKey = !svcDraft.showKey"
                />
              </v-col>
              <v-col cols="12" sm="4"><v-text-field v-model.number="svcDraft.timeout" label="Timeout (s)" type="number" step="any" variant="outlined" density="compact" /></v-col>
            </template>
          </v-row>
        </v-card-text>
        <v-card-actions>
          <template v-if="svcKind === 'llm'">
            <v-btn
              variant="tonal"
              prepend-icon="mdi-lan-connect"
              :loading="llmTesting"
              :disabled="!svcDraft.api_base_url?.trim() || !svcDraft.api_model_name?.trim()"
              title="用当前表单值打一次 OpenAI 风格请求（不保存、不写配置）"
              @click="testLlm"
            >
              测试
            </v-btn>
            <span
              v-if="llmTestResult"
              class="text-caption"
              :class="llmTestResult.ok ? 'text-success' : 'text-error'"
              :title="llmTestResult.detail || ''"
            >
              {{ llmTestResult.ok
                ? `连接成功（${llmTestResult.duration_ms} ms）`
                : (llmTestResult.detail || '失败').slice(0, 80) }}
            </span>
          </template>
          <template v-if="svcKind === 'tts'">
            <v-btn
              variant="tonal"
              prepend-icon="mdi-volume-high"
              :loading="svcTesting"
              :disabled="!svcDraft.azure_tts_region?.trim() || !svcDraft.azure_tts_key?.trim()"
              title="用当前 region/key 合成一句固定话术并试听（不保存、不写配置）"
              @click="testTts"
            >
              测试
            </v-btn>
            <span
              v-if="svcTestResult"
              class="text-caption"
              :class="svcTestResult.ok ? 'text-success' : 'text-error'"
              :title="svcTestResult.detail || ''"
            >
              {{ svcTestResult.ok
                ? `合成成功（${svcTestResult.duration_ms} ms），已播放试听`
                : (svcTestResult.detail || '失败').slice(0, 80) }}
            </span>
          </template>
          <v-spacer />
          <v-btn variant="text" @click="svcDialog = false">取消</v-btn>
          <v-btn color="primary" variant="flat" @click="commitService">确定</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ============ 删除服务确认（含引用警告） ============ -->
    <v-dialog v-model="delDialog" max-width="460">
      <v-card v-if="delTarget">
        <v-card-title class="text-h6">删除服务 {{ delTarget.id }}？</v-card-title>
        <v-card-text>
          <template v-if="delTarget.refs.length">
            <v-alert type="warning" variant="tonal" density="compact" class="mb-2">
              该服务正被以下配置引用，删除后这些引用将被自动清空：
              <ul class="mt-1 mb-0">
                <li v-for="r in delTarget.refs" :key="r">{{ r }}</li>
              </ul>
            </v-alert>
          </template>
          <div v-else class="text-body-2">该服务当前没有被引用。</div>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="delDialog = false">取消</v-btn>
          <v-btn color="error" variant="flat" @click="doDeleteService">删除</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ============ 清除密钥并重新进入初始化 ============ -->
    <v-dialog v-model="resetDialog" max-width="540">
      <v-card title="清除密钥并重新进入初始化？">
        <v-card-text>
          <v-alert type="warning" variant="tonal" density="compact" class="mb-3">
            保存后 <code>vedal.auth_key</code> 键会被<strong>删除</strong>（不是设空串），本面板立即变为
            设置向导，管理面对所有人（含匿名）锁定；<strong>模块重启将被拒绝</strong>，
            直到完成向导或用 <code>--skip-init-gate</code> 启动 vedal 旁路。恢复只能通过
            重新完成设置向导。
          </v-alert>
          <div class="text-body-2">
            如果你只是想关闭鉴权，请把 Auth key 清空后保存（保留键、值为空串）。
          </div>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" :disabled="resetting" @click="resetDialog = false">取消</v-btn>
          <v-btn color="error" variant="flat" :loading="resetting" @click="clearAuthKeyAndRestartSetup">
            确认清除
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </v-container>
</template>

<script lang="ts" setup>
import { ref, computed, onMounted } from 'vue'
import { api, ApiError } from '@/stores/connection'
import TagInput from '@/components/tags/TagInput.vue'

// ---------- 类型 ----------
interface LLMEntry {
  id: string
  display_name: string
  api_base_url: string
  api_key: string
  api_model_name: string
  extraRaw: string
  extraError: string
  timeout: number
  showKey?: boolean
}
interface TTSEntry {
  id: string
  display_name: string
  type: string
  azure_tts_region: string
  azure_tts_key: string
  timeout: number
  showKey?: boolean
}
type ServiceKind = 'llm' | 'tts'

interface SaveResult {
  status: string
  changed_schemas: string[]
  reloads: Record<string, { status: string; detail?: string }>
  cleared_references: string[]
}

const KNOWN_SCHEMAS = ['server', 'neuro_sama', 'stream', 'vedal']

// 与后端 log_kit.LEVELS 一致；`trace` 刻意不提供（会挂 MessageLoggerMiddleware，更吵）。
const logLevels = [
  { title: 'Debug', value: 'debug' },
  { title: 'Info', value: 'info' },
  { title: 'Warning', value: 'warning' },
  { title: 'Error', value: 'error' },
]

// ---------- 状态 ----------
const cfg = ref<Record<string, any> | null>(null)
const baseline = ref('')
const tab = ref('services')
const busy = ref(false)
const msg = ref('')
const msgType = ref<'success' | 'error' | 'warning' | 'info'>('info')
/** Vedal auth_key 的明文/掩码切换（仿 Services 的 api_key）。 */
const showAuthKey = ref(false)

/** 生成 32 字节随机 key（hex）——不引入额外依赖，浏览器 crypto 即可。 */
function genAuthKey(): void {
  if (!cfg.value) return
  const bytes = new Uint8Array(32)
  crypto.getRandomValues(bytes)
  cfg.value.vedal.auth_key = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')
}

/** 清除 auth_key 键（不是设空串）并保存：保存后 vedal 进入 INIT，面板变向导。 */
const resetDialog = ref(false)
const resetting = ref(false)
const clearAuthKeyAndRestartSetup = async () => {
  if (!cfg.value) return
  resetting.value = true
  try {
    delete cfg.value.vedal.auth_key
    await api<SaveResult>('/manage/config', {
      method: 'PUT',
      body: JSON.stringify({ config: cfg.value }),
    })
    // PUT 成功后 vedal 已切换到 INIT 模式；回首页让 App 的启动判定跳 /setup。
    window.location.href = '/'
  } catch (e) {
    msg.value = '清除密钥失败: ' + errText(e)
    msgType.value = 'error'
    resetting.value = false
  }
}

const svcDialog = ref(false)
const svcKind = ref<ServiceKind>('llm')
const svcEditing = ref<string | null>(null)
const svcDraft = ref<LLMEntry & TTSEntry | null>(null)

const delDialog = ref(false)
const delTarget = ref<{ kind: ServiceKind; id: string; refs: string[] } | null>(null)

const extraRaw = ref<Record<string, string>>({})
const extraErrors = ref<Record<string, string>>({})

// ---------- azure TTS region 与凭据自检 ----------

/** 常用 Azure Speech region（列表外的一律走"自定义"）。 */
const AZURE_REGIONS = [
  'eastasia', 'southeastasia', 'centralus', 'eastus', 'eastus2', 'northcentralus',
  'southcentralus', 'westus2', 'westus3', 'northeurope', 'westeurope', 'uksouth',
  'francecentral', 'germanywestcentral', 'swedencentral', 'japaneast', 'koreacentral',
  'australiaeast', 'canadacentral', 'brazilsouth',
]
const regionItems = [
  ...AZURE_REGIONS.map((r) => ({ title: r, value: r })),
  { title: '自定义…', value: '__custom__' },
]
const regionCustom = ref(false)

const onRegionSelect = (v: unknown) => {
  if (!svcDraft.value) return
  if (v === '__custom__') {
    regionCustom.value = true
    return
  }
  svcDraft.value.azure_tts_region = String(v ?? '')
}

const svcTesting = ref(false)
const svcTestResult = ref<{ ok: boolean; detail?: string; duration_ms?: number } | null>(null)

/** LLM 连通性自检（与向导共用 /manage/llm-test；结果就地显示，不保存）。 */
const llmTesting = ref(false)
const llmTestResult = ref<{ ok: boolean; detail?: string; duration_ms?: number } | null>(null)

const testLlm = async () => {
  const d = svcDraft.value
  if (!d) return
  let extra: Record<string, unknown> = {}
  if (d.extraRaw && d.extraRaw.trim()) {
    try {
      const parsed = JSON.parse(d.extraRaw)
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
        throw new Error('必须是 JSON 对象')
      }
      extra = parsed
    } catch {
      llmTestResult.value = { ok: false, detail: 'Extra body 不是合法 JSON 对象' }
      return
    }
  }
  llmTesting.value = true
  llmTestResult.value = null
  try {
    const res = await api<{ ok: boolean; detail?: string; duration_ms?: number }>(
      '/manage/llm-test',
      {
        method: 'POST',
        body: JSON.stringify({
          base_url: d.api_base_url,
          api_key: d.api_key,
          model: d.api_model_name,
          api_extra_body: extra,
          timeout: d.timeout,
        }),
      },
    )
    llmTestResult.value = res
  } catch (err) {
    llmTestResult.value = { ok: false, detail: errText(err) }
  } finally {
    llmTesting.value = false
  }
}

/** 用表单当前值（未保存也行）打 vedal 自检端点，成功则直接试听。 */
const testTts = async () => {
  const d = svcDraft.value
  if (!d) return
  svcTesting.value = true
  svcTestResult.value = null
  try {
    const res = await api<{
      ok: boolean
      detail?: string
      duration_ms?: number
      audio?: string
      mime?: string
    }>('/manage/tts/test', {
      method: 'POST',
      body: JSON.stringify({ region: d.azure_tts_region, key: d.azure_tts_key }),
    })
    svcTestResult.value = res
    if (res.ok && res.audio) {
      new Audio(`data:${res.mime ?? 'audio/mpeg'};base64,${res.audio}`).play().catch(() => {
        /* 自动播放被拦截：结果文案仍显示成功 */
      })
    }
  } catch (err) {
    svcTestResult.value = { ok: false, detail: errText(err) }
  } finally {
    svcTesting.value = false
  }
}

const idRule = (v: string) =>
  /^[A-Za-z0-9_.-]{1,64}$/.test(v || '') || '仅允许字母/数字/./-/_（1-64 位）'

/** Display Name → Service ID：统一小写，空格与除 `.` 外的符号转连字符。 */
const slugify = (name: string): string => {
  const s = name
    .toLowerCase()
    .trim()
    .replace(/[^\w.-]+/g, '-')
    .replace(/-{2,}/g, '-')
    .replace(/^[-.]+|[-.]+$/g, '')
    .slice(0, 64)
  return s || 'service'
}

/** 与同注册表已有 id 撞车时追加 -2/-3…（自动生成只发生在新增模式）。 */
const uniqueSlug = (slug: string, kind: ServiceKind): string => {
  const reg = kind === 'llm'
    ? cfg.value?.server.llm_services ?? {}
    : cfg.value?.server.tts_services ?? {}
  if (!reg[slug]) return slug
  for (let n = 2; ; n++) {
    const cand = `${slug}-${n}`.slice(0, 64)
    if (!reg[cand]) return cand
  }
}

/** 新增模式下 id 跟随 Display Name 自动生成；用户手动编辑过 id 就停止跟随。 */
const svcIdAuto = ref(false)

const onDisplayNameInput = (v: unknown) => {
  if (!svcIdAuto.value || svcEditing.value || !svcDraft.value) return
  const name = String(v ?? '')
  svcDraft.value.id = name.trim() ? uniqueSlug(slugify(name), svcKind.value) : ''
}

// ---------- 加载 ----------
const normalize = (doc: Record<string, any>) => {
  doc.server = doc.server || {}
  doc.server.llm_services = doc.server.llm_services || {}
  doc.server.tts_services = doc.server.tts_services || {}
  doc.neuro_sama = doc.neuro_sama || {}
  const n = doc.neuro_sama
  delete n.system_prompt_base // 已迁移到数据库（Persona 页），旧配置键不再保留
  n.model = n.model ?? ''
  n.tts = n.tts ?? 'null'
  n.max_steps = n.max_steps ?? 10
  n.max_context_messages = n.max_context_messages ?? 60
  n.tool_timeout = n.tool_timeout ?? 60
  n.memory_char_limit = n.memory_char_limit ?? 4000
  n.caption_hide_ms = n.caption_hide_ms ?? 1000
  n.caption_step_gap_ms = n.caption_step_gap_ms ?? 1000
  delete n.mcp_servers // 已迁移到数据库（Neuro Sama → Tools），旧配置键不再保留
  n.host = n.host ?? '127.0.0.1'
  n.port = n.port ?? 8000
  n.external_url = n.external_url ?? ''
  n.log_level = n.log_level ?? 'info'
  doc.stream = doc.stream || {}
  const s = doc.stream
  s.host = s.host ?? '127.0.0.1'
  s.port = s.port ?? 8200
  s.external_url = s.external_url ?? ''
  s.neuro_url = s.neuro_url ?? ''
  s.channel = s.channel ?? 'stream'
  s.log_level = s.log_level ?? 'info'
  s.scene_context = s.scene_context ?? 'You are streaming on Twitch now.'
  s.messages_per_round = s.messages_per_round ?? 5
  s.speech_cooldown_ms = s.speech_cooldown_ms ?? 1000
  s.game_tool_wait_speech = s.game_tool_wait_speech ?? true
  s.chess = s.chess || {}
  const chess = s.chess
  chess.enabled = chess.enabled ?? true
  chess.token = chess.token ?? ''
  chess.base_url = chess.base_url ?? 'https://lichess.org'
  chess.ai_level = chess.ai_level ?? 3
  chess.clock_limit = chess.clock_limit ?? 900
  chess.clock_increment = chess.clock_increment ?? 15
  chess.color = chess.color ?? 'white'
  s.empty_queue_behavior = s.empty_queue_behavior ?? 'placeholder'
  s.placeholder_message = s.placeholder_message ?? 'No new messages. Say something to your viewers!'
  s.default_title = s.default_title ?? 'AI VTuber chatting with chat!'
  s.default_category = s.default_category ?? 'Just Chatting'
  s.default_tags = Array.isArray(s.default_tags) ? s.default_tags : []
  s.chatbot = s.chatbot || {}
  const c = s.chatbot
  delete c.system_prompt // 已迁移到数据库（Stream → Chatbot 页），旧配置键不再保留
  c.enabled = c.enabled ?? true
  c.model = c.model ?? ''
  c.max_concurrent = c.max_concurrent ?? 10
  c.interval_jitter = c.interval_jitter ?? 0.2
  c.interval_s = c.interval_s ?? 10
  c.count = c.count ?? 3
  doc.vedal = doc.vedal || {}
  doc.vedal.host = doc.vedal.host ?? '127.0.0.1'
  doc.vedal.port = doc.vedal.port ?? 8100
  doc.vedal.external_url = doc.vedal.external_url ?? ''
  doc.vedal.log_level = doc.vedal.log_level ?? 'info'
  doc.vedal.auth_key = doc.vedal.auth_key ?? ''
}

const loadConfig = async () => {
  try {
    busy.value = true
    const data = await api<{ config: Record<string, any> }>('/manage/config')
    normalize(data.config)
    cfg.value = data.config
    baseline.value = JSON.stringify(data.config)
    resetExtra()
    msg.value = ''
  } catch (e) {
    msg.value = '加载配置失败: ' + errText(e)
    msgType.value = 'error'
  } finally {
    busy.value = false
  }
}

const errText = (e: unknown) => (e instanceof ApiError || e instanceof Error ? e.message : 'Unknown error')

const resetExtra = () => {
  extraRaw.value = {}
  extraErrors.value = {}
  for (const name of extraSchemas.value) {
    extraRaw.value[name] = JSON.stringify(cfg.value![name], null, 2)
  }
}

const extraSchemas = computed(() =>
  cfg.value ? Object.keys(cfg.value).filter((k) => !KNOWN_SCHEMAS.includes(k)) : []
)

const onExtraInput = (name: string, v: string) => {
  extraRaw.value[name] = v
  if (!cfg.value) return
  try {
    const parsed = JSON.parse(v || '{}')
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
      throw new Error('必须是 JSON 对象')
    }
    cfg.value[name] = parsed
    extraErrors.value[name] = ''
  } catch (e) {
    extraErrors.value[name] = 'JSON 不合法: ' + (e instanceof Error ? e.message : String(e))
  }
}

// ---------- 脏检测（逐顶层 schema 与基线深比较） ----------
const dirty = computed(() => {
  const set = new Set<string>()
  if (!cfg.value) return set
  const baseObj = JSON.parse(baseline.value || '{}')
  const names = new Set<string>([...Object.keys(baseObj), ...Object.keys(cfg.value)])
  for (const name of names) {
    if (extraErrors.value[name]) {
      set.add(name)
      continue
    }
    const now = JSON.stringify(cfg.value[name] ?? null)
    const was = JSON.stringify(baseObj[name] ?? null)
    if (now !== was) set.add(name)
  }
  return set
})
const dirtyCount = computed(() => dirty.value.size)

// ---------- 服务注册表 ----------
const serviceIds = (kind: ServiceKind): string[] =>
  cfg.value ? Object.keys(kind === 'llm' ? cfg.value.server.llm_services : cfg.value.server.tts_services) : []

const serviceEntry = (kind: ServiceKind, id: string) =>
  (kind === 'llm' ? cfg.value?.server.llm_services[id] : cfg.value?.server.tts_services[id]) || {}

/** 某服务被哪些（人类可读的）配置项引用——基于当前工作副本实时计算 */
const usedBy = (kind: ServiceKind, id: string): string[] => {
  if (!cfg.value) return []
  const refs: string[] = []
  if (kind === 'llm') {
    if (cfg.value.neuro_sama.model === id) refs.push('Neuro Sama · Model')
    if (cfg.value.stream.chatbot.model === id) refs.push('Stream · Chatbot Model')
  } else {
    if (cfg.value.neuro_sama.tts === id) refs.push('Neuro Sama · TTS')
  }
  return refs
}

const llmItems = computed(() => [
  { title: '— 未配置 —', value: '', subtitle: 'neuro 对话将明确报错 / chatbot 暂停' },
  ...serviceIds('llm').map((id) => ({
    title: cfg.value!.server.llm_services[id].display_name || id,
    value: id,
      subtitle: `${cfg.value!.server.llm_services[id].api_model_name || '?'} · ${shortUrl(cfg.value!.server.llm_services[id].api_base_url)}`,
    })),
])

const ttsItems = computed(() => [
  { title: '— 关闭（不产语音事件）', value: '' },
  { title: 'null（内置虚拟 TTS：无音频、估算时长驱动字幕）', value: 'null' },
  ...serviceIds('tts').map((id) => ({
    title: cfg.value!.server.tts_services[id].display_name || id,
    value: id,
  })),
])

const shortUrl = (u?: string) => {
  if (!u) return '?'
  try {
    return new URL(u).host
  } catch {
    return u
  }
}

const openServiceDialog = (kind: ServiceKind, id: string | null) => {
  svcKind.value = kind
  svcEditing.value = id
  svcIdAuto.value = id === null
  svcTestResult.value = null
  llmTestResult.value = null
  const e = id ? (kind === 'llm' ? cfg.value!.server.llm_services[id] : cfg.value!.server.tts_services[id]) : {}
  // 编辑已有条目时 region 不在常用列表 → 自动进自定义模式显示真实值
  regionCustom.value = Boolean(
    kind === 'tts' && e.azure_tts_region && !AZURE_REGIONS.includes(String(e.azure_tts_region)),
  )
  svcDraft.value = {
    id: id || '',
    display_name: e.display_name || '',
    api_base_url: e.api_base_url || '',
    api_key: e.api_key || '',
    api_model_name: e.api_model_name || '',
    extraRaw: e.api_extra_body ? JSON.stringify(e.api_extra_body, null, 2) : '',
    extraError: '',
    timeout: e.timeout ?? (kind === 'llm' ? 60 : 10),
    type: e.type || 'azure_tts',
    azure_tts_region: e.azure_tts_region || '',
    azure_tts_key: e.azure_tts_key || '',
    showKey: false,
  }
  svcDialog.value = true
}

const commitService = () => {
  const d = svcDraft.value
  if (!d || !cfg.value) return
  // idRule 是 Vuetify 风格：通过=true，失败=错误字符串（truthy！）。
  // 必须用 !== true 判断，`!idRule(...)` 会让任何非法 id（含空串）直接落库。
  const idCheck = idRule(d.id)
  if (idCheck !== true) {
    msg.value = 'Service ID 不合法：' + idCheck
    msgType.value = 'error'
    return
  }
  const reg = svcKind.value === 'llm' ? cfg.value.server.llm_services : cfg.value.server.tts_services
  if (!svcEditing.value && reg[d.id]) {
    msg.value = `服务 id ${d.id} 已存在`
    msgType.value = 'error'
    return
  }
  let entry: Record<string, any>
  if (svcKind.value === 'llm') {
    let extra: Record<string, any> = {}
    if (d.extraRaw && d.extraRaw.trim()) {
      try {
        extra = JSON.parse(d.extraRaw)
        if (typeof extra !== 'object' || extra === null || Array.isArray(extra)) throw new Error('必须是 JSON 对象')
      } catch (e) {
        d.extraError = 'JSON 不合法'
        return
      }
    }
    entry = {
      display_name: d.display_name || d.id,
      api_base_url: d.api_base_url,
      api_key: d.api_key,
      api_model_name: d.api_model_name,
      api_extra_body: extra,
      timeout: Number(d.timeout) || 60,
    }
  } else {
    entry = {
      display_name: d.display_name || d.id,
      type: d.type,
      azure_tts_region: d.azure_tts_region,
      azure_tts_key: d.azure_tts_key,
      timeout: Number(d.timeout) || 10,
    }
  }
  if (svcEditing.value && svcEditing.value !== d.id) {
    delete reg[svcEditing.value]
    // 改 id 视同删除+新建：同步改写引用（本会话内安全，服务端还会做悬空兜底清理）
    rewriteRefs(svcKind.value, svcEditing.value, d.id)
  }
  reg[d.id] = entry
  svcDialog.value = false
}

const rewriteRefs = (kind: ServiceKind, from: string, to: string) => {
  if (!cfg.value) return
  if (kind === 'llm') {
    if (cfg.value.neuro_sama.model === from) cfg.value.neuro_sama.model = to
    if (cfg.value.stream.chatbot.model === from) cfg.value.stream.chatbot.model = to
  } else if (cfg.value.neuro_sama.tts === from) {
    cfg.value.neuro_sama.tts = to
  }
}

const confirmDeleteService = (kind: ServiceKind, id: string) => {
  delTarget.value = { kind, id, refs: usedBy(kind, id) }
  delDialog.value = true
}

const doDeleteService = () => {
  const t = delTarget.value
  if (!t || !cfg.value) return
  const reg = t.kind === 'llm' ? cfg.value.server.llm_services : cfg.value.server.tts_services
  delete reg[t.id]
  if (t.refs.length) {
    if (t.kind === 'llm') {
      if (cfg.value.neuro_sama.model === t.id) cfg.value.neuro_sama.model = ''
      if (cfg.value.stream.chatbot.model === t.id) cfg.value.stream.chatbot.model = ''
    } else if (cfg.value.neuro_sama.tts === t.id) {
      cfg.value.neuro_sama.tts = 'null'
    }
    msg.value = `已删除服务 ${t.id} 并清空其引用（保存后生效）`
    msgType.value = 'warning'
  }
  delDialog.value = false
}

// ---------- 保存 / 放弃 / 重载 ----------
const save = async () => {
  if (!cfg.value) return
  if (Object.values(extraErrors.value).some(Boolean)) {
    msg.value = 'Advanced 页存在 JSON 语法错误，已阻止保存'
    msgType.value = 'error'
    return
  }
  try {
    busy.value = true
    const data = await api<SaveResult>('/manage/config', {
      method: 'PUT',
      body: JSON.stringify({ config: cfg.value }),
    })
    const summary = !data.changed_schemas.length
      ? '已保存（服务端对比无实际变动，未触发重载）'
      : (() => {
          const reloadInfo = Object.entries(data.reloads)
            .map(([m, r]) => `${m}=${r.status}${r.detail ? ` (${r.detail})` : ''}`)
            .join(', ')
          const cleared = data.cleared_references?.length
            ? `；服务端兜底清空引用: ${data.cleared_references.join(', ')}`
            : ''
          const failed = Object.values(data.reloads).some((r) => r.status !== 'ok')
          msgType.value = failed ? 'warning' : 'success'
          return `已保存 [${data.changed_schemas.join(', ')}]；重载: ${reloadInfo || '-'}${cleared}`
        })()
    await loadConfig()
    msg.value = summary
  } catch (e) {
    msg.value = '保存失败: ' + errText(e)
    msgType.value = 'error'
  } finally {
    busy.value = false
  }
}

const discard = async () => {
  if (dirtyCount.value && !confirm('放弃所有未保存的更改？')) return
  await loadConfig()
  msg.value = '已重置为服务器当前配置'
  msgType.value = 'info'
}

const reloadAll = async () => {
  try {
    busy.value = true
    const data = await api<SaveResult>('/manage/config/reload-all', { method: 'POST' })
    const reloadInfo = Object.entries(data.reloads)
      .map(([m, r]) => `${m}=${r.status}${r.detail ? ` (${r.detail})` : ''}`)
      .join(', ')
    msg.value = `重载完成: ${reloadInfo || 'none'}`
    msgType.value = 'success'
  } catch (e) {
    msg.value = '重载失败: ' + errText(e)
    msgType.value = 'error'
  } finally {
    busy.value = false
  }
}

onMounted(loadConfig)
</script>

<style scoped>
.font-mono {
  font-family: 'Monaco', 'Menlo', 'Ubuntu Mono', monospace;
}
</style>
