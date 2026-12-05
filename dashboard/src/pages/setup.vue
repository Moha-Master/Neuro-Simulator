<route lang="json">
{
  "meta": { "fullBleed": true }
}
</route>

<template>
  <div class="setup-root">
    <v-card class="setup-card" elevation="8">
      <v-card-title class="d-flex align-center">
        <v-icon class="mr-2">mdi-shield-key-outline</v-icon>
        Vedal 首次运行设置
      </v-card-title>
      <v-card-subtitle>
        完成向导前，管理面（含配置页）对所有人锁定；只有 vedal 能运行。配置在最后一步一次性提交。
      </v-card-subtitle>

      <v-card-text v-if="booting" class="d-flex justify-center py-10">
        <v-progress-circular indeterminate size="48" width="4" />
      </v-card-text>

      <v-card-text v-else-if="!sessionAlive">
        <v-alert v-if="expiredOnEntry" type="error" variant="tonal" class="mb-4">
          设置已作废，请重启 vedal 获取新安装密钥。
          <div class="text-caption mt-1">
            安装密钥只在 vedal 进程内存在；10 分钟没有有效心跳就会销毁且不会自动再生。
          </div>
        </v-alert>
        <v-alert v-if="frozen" type="error" variant="tonal" class="mb-4">
          {{ frozenMessage || TAKEOVER_TEXT }}
        </v-alert>

        <template v-if="!expiredOnEntry">
          <v-text-field
            v-model="keyInput"
            label="安装密钥（见 vedal 控制台输出）"
            variant="outlined"
            density="compact"
            autofocus
            :disabled="frozen || verifying"
            @keyup.enter="verifyKey(false)"
          />
          <v-alert v-if="keyError" type="error" variant="tonal" density="compact" class="mt-2">
            {{ keyError }}
          </v-alert>
          <div class="d-flex mt-4">
            <v-spacer />
            <v-btn
              color="primary"
              :loading="verifying"
              :disabled="!keyInput || frozen"
              @click="verifyKey(false)"
            >
              验证并继续
            </v-btn>
          </div>
        </template>
      </v-card-text>

      <v-card-text v-else>
        <v-alert v-if="frozen" type="error" variant="tonal" class="mb-3">
          {{ frozenMessage || TAKEOVER_TEXT }}
        </v-alert>

        <v-stepper v-model="step">
          <v-stepper-header>
            <v-stepper-item :value="1" title="安装密钥" :complete="step > 1" />
            <v-divider />
            <v-stepper-item :value="2" title="管理密钥" :complete="step > 2" />
            <v-divider />
            <v-stepper-item :value="3" title="Neuro LLM" :complete="step > 3" />
            <v-divider />
            <v-stepper-item :value="4" title="音频" :complete="step > 4" />
            <v-divider />
            <v-stepper-item :value="5" title="Chatbot" :complete="step > 5" />
            <v-divider />
            <v-stepper-item :value="6" title="审阅并提交" />
          </v-stepper-header>

          <v-stepper-window>
            <!-- 1. 安装密钥 -->
            <v-stepper-window-item :value="1">
              <v-alert type="success" variant="tonal" density="compact">
                安装密钥已验证。向导打开期间前端每 30 秒发一次心跳续期；停止心跳 10 分钟后
                密钥销毁，需要重启 vedal 重新生成。
              </v-alert>
              <div class="text-caption text-medium-emphasis mt-3">
                同一浏览器多标签页共享同一会话；另一个设备用同一密钥验证会接管会话，
                旧设备会收到警示。
              </div>
            </v-stepper-window-item>

            <!-- 2. 管理密钥 -->
            <v-stepper-window-item :value="2">
              <v-text-field
                v-model="draft.vedal.auth_key"
                label="管理密钥（登录 dashboard 用）"
                :type="showAdminKey ? 'text' : 'password'"
                :append-icon="showAdminKey ? 'mdi-eye-off' : 'mdi-eye'"
                variant="outlined"
                density="compact"
                :disabled="lanMode"
                @click:append="showAdminKey = !showAdminKey"
              />
              <div class="d-flex align-center ga-3 mt-2">
                <v-btn variant="tonal" prepend-icon="mdi-key-plus" :disabled="lanMode" @click="genAdminKey">
                  生成
                </v-btn>
                <v-checkbox
                  v-model="lanMode"
                  label="暂不设置（局域网模式）"
                  density="compact"
                  hide-details
                  class="mt-0"
                />
              </div>
              <v-alert v-if="lanMode" type="warning" variant="tonal" density="compact" class="mt-3">
                不设置管理密钥 = 显式关闭鉴权：任何能访问 vedal 端口的人都能管理 dashboard。
                只在完全可信的局域网内使用。
              </v-alert>
              <div v-else class="text-caption text-medium-emphasis mt-2">
                保存即生效；之后可在 Configuration → Vedal 卡轮换，或清除密钥重新进入本向导。
              </div>
            </v-stepper-window-item>

            <!-- 3. Neuro 的 LLM -->
            <v-stepper-window-item :value="3">
              <v-alert v-if="neuroAssigned" type="success" variant="tonal" density="compact" class="mb-3">
                已分配 → {{ neuroAssigned.label }}
              </v-alert>

              <template v-else>
                <v-alert v-if="llmCandidates.length" type="info" variant="tonal" density="compact" class="mb-3">
                  发现了可以用于 Simulated Neuro-sama 的 LLM 服务，是否分配？
                </v-alert>

                <v-radio-group v-if="llmCandidates.length" v-model="neuroChoice" density="compact">
                  <v-radio
                    v-for="c in llmCandidates"
                    :key="c.id"
                    :value="c.id"
                    :label="c.label"
                  />
                  <v-radio value="__new__" label="新建服务" />
                </v-radio-group>

                <div v-if="neuroChoice === '__new__' || !llmCandidates.length" class="mt-2">
                  <LlmServiceForm :form="newLlm" :make-id="(n: string) => uniqueId(slugify(n), 'llm')" />
                  <v-btn
                    variant="tonal"
                    size="small"
                    prepend-icon="mdi-lan-connect"
                    :disabled="!newLlm.api_base_url || !newLlm.api_model_name"
                    @click="testLlm(newLlm)"
                  >
                    测试
                  </v-btn>
                  <div v-if="newLlm.testResult" class="text-caption mt-1" :class="newLlm.testResult.ok ? 'text-success' : 'text-error'">
                    {{ newLlm.testResult.ok
                      ? `连接成功（${newLlm.testResult.duration_ms} ms）`
                      : (newLlm.testResult.detail || '失败').slice(0, 100) }}
                  </div>
                </div>
              </template>
            </v-stepper-window-item>

            <!-- 4. 音频服务 -->
            <v-stepper-window-item :value="4">
              <v-alert v-if="audioAssigned" type="success" variant="tonal" density="compact" class="mb-3">
                已分配 → {{ audioAssigned.label }}
              </v-alert>

              <template v-else>
                <v-alert v-if="ttsCandidates.length" type="info" variant="tonal" density="compact" class="mb-3">
                  发现了可以用于 Neuro 的 TTS 服务，是否分配？
                </v-alert>

                <v-radio-group v-if="ttsCandidates.length" v-model="audioChoice" density="compact">
                  <v-radio
                    v-for="c in ttsCandidates"
                    :key="c.id"
                    :value="c.id"
                    :label="c.label"
                  />
                  <v-radio value="__new__" label="新建服务" />
                  <v-radio value="__skip__" label="跳过（稍后再配）" />
                </v-radio-group>
                <v-radio-group v-else v-model="audioChoice" density="compact">
                  <v-radio value="__new__" label="新建服务" />
                  <v-radio value="__skip__" label="跳过（稍后再配）" />
                </v-radio-group>

                <div v-if="audioChoice === '__new__'" class="mt-2">
                  <TtsServiceForm :form="newTts" :make-id="(n: string) => uniqueId(slugify(n), 'tts')" />
                  <v-btn
                    variant="tonal"
                    size="small"
                    prepend-icon="mdi-volume-high"
                    :disabled="!newTts.azure_tts_region || !newTts.azure_tts_key"
                    @click="testTts(newTts)"
                  >
                    测试
                  </v-btn>
                  <div v-if="newTts.testResult" class="text-caption mt-1" :class="newTts.testResult.ok ? 'text-success' : 'text-error'">
                    {{ newTts.testResult.ok
                      ? `合成成功（${newTts.testResult.duration_ms} ms），已播放试听`
                      : (newTts.testResult.detail || '失败').slice(0, 100) }}
                  </div>
                </div>

                <div v-if="audioChoice === '__skip__'" class="mt-2">
                  <v-radio-group v-model="audioSkipChoice" density="compact">
                    <v-radio value="null" label="内置虚拟 TTS（无声，但保留字幕节奏 ends_at / silent_s）" />
                    <v-radio value="" label="关闭 TTS（不产语音事件）" />
                  </v-radio-group>
                </div>
              </template>
            </v-stepper-window-item>

            <!-- 5. Chatbot -->
            <v-stepper-window-item :value="5">
              <v-switch
                v-model="chatbotEnabled"
                label="启用模拟观众 Chatbot"
                color="primary"
                density="compact"
                hide-details
                inset
              />
              <div class="text-caption text-medium-emphasis mb-3">
                聊天机器人会以模拟观众身份定期发弹幕；它需要一个 LLM 服务（推荐与 Neuro 分开）。
              </div>

              <template v-if="chatbotEnabled">
                <v-alert v-if="!diskChatbotCandidates.length" type="info" variant="tonal" density="compact" class="mb-3">
                  磁盘上还没有可用的 LLM 服务，请为 Chatbot 新建一个。
                </v-alert>
                <v-alert v-else-if="!chatbotUnoccupied.length" type="warning" variant="tonal" density="compact" class="mb-3">
                  磁盘上的 LLM 服务都已被 Neuro 占用。推荐为 Chatbot 新建一个专用服务。
                </v-alert>
                <v-alert v-else type="info" variant="tonal" density="compact" class="mb-3">
                  发现了可以用于 Simulated Chat 的 LLM 服务，是否分配？
                </v-alert>

                <v-radio-group v-if="diskChatbotCandidates.length" v-model="chatbotChoice" density="compact">
                  <v-radio
                    v-for="c in chatbotUnoccupied"
                    :key="c.id"
                    :value="c.id"
                    :label="c.label"
                  />
                  <v-radio value="__new__" :label="chatbotUnoccupied.length ? '新建服务' : '新建服务（推荐）'" />
                  <v-radio
                    v-if="diskNeuroCandidate"
                    value="__same_as_neuro__"
                    :label="`与 Neuro 用同一个（${diskNeuroCandidate.id}）`"
                    class="text-medium-emphasis"
                  />
                </v-radio-group>
                <v-radio-group v-else v-model="chatbotChoice" density="compact">
                  <v-radio value="__new__" label="新建服务" />
                </v-radio-group>

                <div v-if="chatbotChoice === '__new__' || !diskChatbotCandidates.length" class="mt-2">
                  <LlmServiceForm :form="newChatbotLlm" :make-id="(n: string) => uniqueId(slugify(n), 'llm')" />
                  <v-btn
                    variant="tonal"
                    size="small"
                    prepend-icon="mdi-lan-connect"
                    :disabled="!newChatbotLlm.api_base_url || !newChatbotLlm.api_model_name"
                    @click="testLlm(newChatbotLlm)"
                  >
                    测试
                  </v-btn>
                  <div v-if="newChatbotLlm.testResult" class="text-caption mt-1" :class="newChatbotLlm.testResult.ok ? 'text-success' : 'text-error'">
                    {{ newChatbotLlm.testResult.ok
                      ? `连接成功（${newChatbotLlm.testResult.duration_ms} ms）`
                      : (newChatbotLlm.testResult.detail || '失败').slice(0, 100) }}
                  </div>
                </div>
              </template>
            </v-stepper-window-item>

            <!-- 6. 审阅并提交 -->
            <v-stepper-window-item :value="6">
              <div class="text-subtitle-2 mb-2">将写入 config.json 的变更</div>
              <ul class="text-body-2 mb-4">
                <li v-for="(item, index) in reviewItems" :key="index">{{ item }}</li>
              </ul>
              <v-alert v-if="commitError" type="error" variant="tonal" density="compact">
                {{ commitError }}
              </v-alert>
            </v-stepper-window-item>
          </v-stepper-window>
        </v-stepper>

        <v-alert v-if="formError" type="error" variant="tonal" density="compact" class="mt-3">
          {{ formError }}
        </v-alert>

        <div class="d-flex align-center mt-4">
          <v-btn v-if="step > 1" variant="text" :disabled="committing" @click="step--">上一步</v-btn>
          <v-spacer />
          <v-btn v-if="step < 6" color="primary" :disabled="!canNext" @click="next">下一步</v-btn>
          <v-btn
            v-if="step === 6"
            color="success"
            :loading="committing"
            :disabled="frozen || sessionDead"
            @click="commit"
          >
            应用并完成
          </v-btn>
        </div>
      </v-card-text>
    </v-card>
  </div>
</template>

<script lang="ts" setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, ApiError } from '@/stores/connection'

/**
 * 安装密钥心跳周期。与后端 SETUP_KEY_TTL_S（10 分钟）配合：只要心跳持续，
 * key 永久有效；停止心跳 10 分钟后销毁，只能重启 vedal。
 */
const SETUP_HEARTBEAT_MS = 30000
const TAKEOVER_TEXT = '有另一个用户正在进行设置，如果不是你的操作，请立即结束进程并检查设备网络安全'
const RESTART_TEXT = '设置已作废，请重启 vedal 获取新安装密钥'

const SETUP_HEADER = 'X-NS-Setup-Key'

// ---------- 全局状态 ----------
const booting = ref(true)
const step = ref(1)
const sessionAlive = ref(false)
const expiredOnEntry = ref(false)
const frozen = ref(false)
const frozenMessage = ref('')
const sessionDead = ref(false)
const keyInput = ref('')
const setupKey = ref('')
const verifying = ref(false)
const keyError = ref('')
const heartbeat = ref<number | null>(null)

const draft = ref<Record<string, any>>({})
const diskConfig = ref<Record<string, any>>({})

const showAdminKey = ref(false)
const lanMode = ref(false)
const committing = ref(false)
const commitError = ref('')
const formError = ref('')

// ---------- 候选（硬规则：只读磁盘现存配置） ----------
interface Candidate { id: string; entry: Record<string, any>; label: string }

const hostOf = (url: string): string => {
  try {
    return new URL(url).host
  } catch {
    return url || '?'
  }
}

const diskLlmEntries = computed<Record<string, any>>(
  () => diskConfig.value?.server?.llm_services ?? {},
)
const diskTtsEntries = computed<Record<string, any>>(
  () => diskConfig.value?.server?.tts_services ?? {},
)

const llmCandidates = computed<Candidate[]>(() =>
  Object.entries(diskLlmEntries.value)
    .filter(([, e]) => e?.api_base_url && e?.api_model_name)
    .map(([id, e]) => ({
      id,
      entry: e,
      label: `${e.display_name || id} — ${e.api_model_name} @ ${hostOf(e.api_base_url)}`,
    })),
)

const ttsCandidates = computed<Candidate[]>(() =>
  Object.entries(diskTtsEntries.value)
    .filter(([, e]) => e?.azure_tts_region && e?.azure_tts_key)
    .map(([id, e]) => ({
      id,
      entry: e,
      label: `${e.display_name || id} — region ${e.azure_tts_region}`,
    })),
)

const diskNeuroModel = computed<string>(() => diskConfig.value?.neuro_sama?.model || '')
const diskNeuroCandidate = computed<Candidate | null>(
  () => llmCandidates.value.find((c) => c.id === diskNeuroModel.value) ?? null,
)
const diskChatbotCandidates = computed<Candidate[]>(() => llmCandidates.value)
const chatbotUnoccupied = computed<Candidate[]>(() =>
  diskChatbotCandidates.value.filter((c) => c.id !== diskNeuroModel.value),
)

// ---------- 第 3 步 ----------
const neuroChoice = ref('__new__')
const neuroAssigned = computed<Candidate | null>(() => {
  const id = draft.value?.neuro_sama?.model
  if (!id) return null
  return llmCandidates.value.find((c) => c.id === id) ?? null
})
const newLlm = ref(blankLlm())

// ---------- 第 4 步 ----------
const audioChoice = ref('null')
const audioSkipChoice = ref('null')
const audioAssigned = computed<Candidate | null>(() => {
  const refId = draft.value?.neuro_sama?.tts
  if (!refId) return null
  return ttsCandidates.value.find((c) => c.id === refId) ?? null
})
const newTts = ref(blankTts())

// ---------- 第 5 步 ----------
const chatbotEnabled = ref(true)
const chatbotChoice = ref('__new__')
const newChatbotLlm = ref(blankLlm())

// ---------- 表单工具 ----------
function blankLlm() {
  return {
    display_name: '',
    id: '',
    api_base_url: '',
    api_key: '',
    api_model_name: '',
    extraRaw: '',
    timeout: 60,
    showKey: false,
    testResult: null as null | { ok: boolean; detail?: string; duration_ms?: number },
  }
}

function blankTts() {
  return {
    display_name: '',
    id: '',
    azure_tts_region: '',
    azure_tts_key: '',
    timeout: 10,
    showKey: false,
    testResult: null as null | { ok: boolean; detail?: string; duration_ms?: number },
  }
}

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

const uniqueId = (slug: string, kind: 'llm' | 'tts'): string => {
  const reg = kind === 'llm'
    ? draft.value?.server?.llm_services ?? {}
    : draft.value?.server?.tts_services ?? {}
  if (!reg[slug]) return slug
  for (let n = 2; ; n++) {
    const cand = `${slug}-${n}`.slice(0, 64)
    if (!reg[cand]) return cand
  }
}

const ensureId = (form: { display_name: string; id: string }, kind: 'llm' | 'tts') => {
  if (!form.id) form.id = uniqueId(slugify(form.display_name || 'service'), kind)
}

const setupHeaders = (): Record<string, string> => ({ [SETUP_HEADER]: setupKey.value })

/** ApiError.message 对 JSON detail 会带引号；取回人类可读文本。 */
function detailText(e: unknown): string {
  if (e instanceof ApiError) {
    try {
      const parsed = JSON.parse(e.message)
      if (typeof parsed === 'string') return parsed
      if (parsed && typeof parsed === 'object' && 'detail' in parsed) {
        return String((parsed as Record<string, unknown>).detail)
      }
    } catch {
      /* 不是 JSON：原样返回 */
    }
    return e.message
  }
  return e instanceof Error ? e.message : String(e)
}

// ---------- 启动：读 setup_state ----------
onMounted(async () => {
  try {
    const resp = await fetch('/public/setup_state', { headers: { Accept: 'application/json' } })
    const data = await resp.json()
    if (data?.initialized) {
      window.location.href = '/'
      return
    }
    expiredOnEntry.value = data?.key === 'expired'
  } catch {
    window.location.href = '/'
    return
  } finally {
    booting.value = false
  }
})

// ---------- 安装密钥验证 / 心跳 ----------
async function verifyKey(silent: boolean) {
  const key = keyInput.value.trim()
  if (!key && !setupKey.value) return
  const useKey = setupKey.value || key
  if (!silent) {
    verifying.value = true
    keyError.value = ''
  }
  try {
    await api('/setup/verify', {
      method: 'POST',
      headers: setupHeadersFor(useKey),
      body: JSON.stringify({ key: useKey }),
    })
    setupKey.value = useKey
    sessionAlive.value = true
    sessionDead.value = false
    frozen.value = false
    keyError.value = ''
    if (!draft.value?.vedal) await loadDiskConfig()
    startHeartbeat()
  } catch (e) {
    const status = e instanceof ApiError ? e.status : 0
    if (status === 410) {
      // 另一个标签页/设备已经 commit：本会话作废是正常结果，直接回 dashboard。
      const initialized = await isInitializedNow()
      if (initialized) {
        stopHeartbeat()
        window.location.href = '/'
        return
      }
      frozen.value = true
      sessionDead.value = true
      frozenMessage.value = detailText(e) || TAKEOVER_TEXT
      keyError.value = frozenMessage.value
      stopHeartbeat()
    } else if (status === 401) {
      if (silent) {
        sessionDead.value = true
        stopHeartbeat()
        keyError.value = RESTART_TEXT
      } else {
        keyError.value = '安装密钥不正确'
      }
    } else {
      keyError.value = e instanceof Error ? e.message : '验证失败'
    }
  } finally {
    verifying.value = false
  }
}

/** 重新读一次 setup_state（心跳 410 时区分"被接管/到期"与"另一处已提交"）。 */
async function isInitializedNow(): Promise<boolean> {
  try {
    const resp = await fetch('/public/setup_state', { headers: { Accept: 'application/json' } })
    if (!resp.ok) return false
    const data = await resp.json()
    return data?.initialized === true
  } catch {
    return false
  }
}

function setupHeadersFor(key: string): Record<string, string> {
  return { [SETUP_HEADER]: key }
}

function startHeartbeat() {
  stopHeartbeat()
  heartbeat.value = window.setInterval(() => {
    verifyKey(true)
  }, SETUP_HEARTBEAT_MS)
}

function stopHeartbeat() {
  if (heartbeat.value !== null) {
    window.clearInterval(heartbeat.value)
    heartbeat.value = null
  }
}

onUnmounted(stopHeartbeat)

// ---------- 读取配置草稿 ----------
async function loadDiskConfig() {
  const data = await api<{ config: Record<string, any> }>('/setup/config', {
    headers: setupHeaders(),
  })
  // draft = 完整配置副本；后续所有步骤只在它上面增改，commit 全量写回。
  draft.value = JSON.parse(JSON.stringify(data.config))
  diskConfig.value = JSON.parse(JSON.stringify(data.config))
  draft.value.server = draft.value.server || {}
  draft.value.server.llm_services = draft.value.server.llm_services || {}
  draft.value.server.tts_services = draft.value.server.tts_services || {}
  draft.value.neuro_sama = draft.value.neuro_sama || {}
  draft.value.stream = draft.value.stream || {}
  draft.value.stream.chatbot = draft.value.stream.chatbot || {}
  draft.value.vedal = draft.value.vedal || {}

  // 初始选择：磁盘上已分配且有效的服务走"快路"，否则按候选/新建呈现。
  neuroChoice.value = draft.value.neuro_sama.model ? draft.value.neuro_sama.model : '__new__'
  audioChoice.value = audioAssigned.value?.id ?? ttsCandidates.value[0]?.id ?? '__new__'
  audioSkipChoice.value = draft.value.neuro_sama.tts === '' ? '' : 'null'

  chatbotEnabled.value = draft.value.stream.chatbot.enabled !== false
  chatbotChoice.value = chatbotUnoccupied.value[0]?.id ?? '__new__'
}

// ---------- 管理密钥 ----------
function genAdminKey() {
  const bytes = new Uint8Array(32)
  crypto.getRandomValues(bytes)
  draft.value.vedal.auth_key = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

// ---------- LLM / TTS 表单 ----------
async function testLlm(form: ReturnType<typeof blankLlm>) {
  let extra: Record<string, unknown> = {}
  if (form.extraRaw && form.extraRaw.trim()) {
    try {
      const parsed = JSON.parse(form.extraRaw)
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
        throw new Error('必须是 JSON 对象')
      }
      extra = parsed
    } catch {
      form.testResult = { ok: false, detail: 'Extra body 不是合法 JSON 对象' }
      return
    }
  }
  form.testResult = null
  try {
    const res = await api<{ ok: boolean; detail?: string; duration_ms?: number }>(
      '/setup/llm-test',
      {
        method: 'POST',
        headers: setupHeaders(),
        body: JSON.stringify({
          base_url: form.api_base_url,
          api_key: form.api_key,
          model: form.api_model_name,
          api_extra_body: extra,
          timeout: form.timeout,
        }),
      },
    )
    form.testResult = res
  } catch (e) {
    form.testResult = { ok: false, detail: e instanceof Error ? e.message : '测试失败' }
  }
}

async function testTts(form: ReturnType<typeof blankTts>) {
  form.testResult = null
  try {
    const res = await api<{
      ok: boolean
      detail?: string
      duration_ms?: number
      audio?: string
      mime?: string
    }>('/setup/tts-test', {
      method: 'POST',
      headers: setupHeaders(),
      body: JSON.stringify({ region: form.azure_tts_region, key: form.azure_tts_key }),
    })
    form.testResult = res
    if (res.ok && res.audio) {
      new Audio(`data:${res.mime ?? 'audio/mpeg'};base64,${res.audio}`).play().catch(() => {
        /* 自动播放被拦截：结果文案仍显示成功 */
      })
    }
  } catch (e) {
    form.testResult = { ok: false, detail: e instanceof Error ? e.message : '测试失败' }
  }
}

function writeLlm(form: ReturnType<typeof blankLlm>, bind: 'neuro' | 'chatbot'): boolean {
  ensureId(form, 'llm')
  if (!form.api_base_url.trim() || !form.api_model_name.trim()) {
    formError.value = 'LLM 服务需要填写 base URL 与 model name'
    return false
  }
  let extra: Record<string, unknown> = {}
  if (form.extraRaw.trim()) {
    try {
      extra = JSON.parse(form.extraRaw)
    } catch {
      formError.value = 'Extra body 不是合法 JSON'
      return false
    }
  }
  draft.value.server.llm_services[form.id] = {
    display_name: form.display_name || form.id,
    api_base_url: form.api_base_url.trim(),
    api_key: form.api_key,
    api_model_name: form.api_model_name.trim(),
    api_extra_body: extra,
    timeout: Number(form.timeout) || 60,
  }
  if (bind === 'neuro') draft.value.neuro_sama.model = form.id
  else draft.value.stream.chatbot.model = form.id
  formError.value = ''
  return true
}

function writeTts(form: ReturnType<typeof blankTts>): boolean {
  ensureId(form, 'tts')
  if (!form.azure_tts_region.trim() || !form.azure_tts_key.trim()) {
    formError.value = 'TTS 服务需要填写 region 与 key'
    return false
  }
  draft.value.server.tts_services[form.id] = {
    display_name: form.display_name || form.id,
    type: 'azure_tts',
    azure_tts_region: form.azure_tts_region.trim(),
    azure_tts_key: form.azure_tts_key,
    timeout: Number(form.timeout) || 10,
  }
  draft.value.neuro_sama.tts = form.id
  formError.value = ''
  return true
}

// ---------- 步骤推进 ----------
const canNext = computed(() => {
  if (!sessionAlive.value || sessionDead.value) return false
  if (step.value === 2) return lanMode.value || Boolean(draft.value?.vedal?.auth_key)
  if (step.value === 3) {
    if (neuroAssigned.value) return true
    if (neuroChoice.value === '__new__') {
      return Boolean(newLlm.value.api_base_url && newLlm.value.api_model_name)
    }
    return Boolean(neuroChoice.value)
  }
  if (step.value === 4) {
    if (audioAssigned.value) return true
    if (audioChoice.value === '__new__') {
      return Boolean(newTts.value.azure_tts_region && newTts.value.azure_tts_key)
    }
    return true
  }
  if (step.value === 5) {
    if (!chatbotEnabled.value) return true
    if (chatbotChoice.value === '__new__' || !diskChatbotCandidates.value.length) {
      return Boolean(newChatbotLlm.value.api_base_url && newChatbotLlm.value.api_model_name)
    }
    return Boolean(chatbotChoice.value)
  }
  return true
})

function next() {
  if (!canNext.value) return
  formError.value = ''
  if (step.value === 2) {
    if (lanMode.value) draft.value.vedal.auth_key = ''
    else if (!draft.value.vedal.auth_key) {
      formError.value = '请设置管理密钥，或勾选局域网模式'
      return
    }
  }
  if (step.value === 3 && !neuroAssigned.value) {
    if (neuroChoice.value === '__new__') {
      if (!writeLlm(newLlm.value, 'neuro')) return
    } else {
      draft.value.neuro_sama.model = neuroChoice.value
    }
  }
  if (step.value === 4 && !audioAssigned.value) {
    if (audioChoice.value === '__new__') {
      if (!writeTts(newTts.value)) return
    } else if (audioChoice.value === '__skip__') {
      draft.value.neuro_sama.tts = audioSkipChoice.value
    } else {
      draft.value.neuro_sama.tts = audioChoice.value
    }
  }
  if (step.value === 5) {
    if (!chatbotEnabled.value) {
      draft.value.stream.chatbot.enabled = false
    } else {
      draft.value.stream.chatbot.enabled = true
      if (chatbotChoice.value === '__same_as_neuro__') {
        draft.value.stream.chatbot.model = diskNeuroModel.value
      } else if (chatbotChoice.value === '__new__' || !diskChatbotCandidates.value.length) {
        if (!writeLlm(newChatbotLlm.value, 'chatbot')) return
      } else {
        draft.value.stream.chatbot.model = chatbotChoice.value
      }
    }
  }
  step.value += 1
}

// ---------- 审阅 ----------
const ttsLabel = (value: string): string => {
  if (value === 'null') return '内置虚拟 TTS（无声、保留节奏）'
  if (!value) return '关闭'
  return value
}

const reviewItems = computed<string[]>(() => {
  if (!draft.value || !diskConfig.value) return []
  const items: string[] = []
  const adminKey = draft.value.vedal?.auth_key ?? ''
  items.push(
    adminKey
      ? `管理密钥：设置（${adminKey.slice(0, 4)}…，保存后用它登录）`
      : '管理密钥：不设置（局域网模式，任何可达者都能管理）',
  )
  const diskLlm = diskConfig.value.server?.llm_services ?? {}
  const diskTts = diskConfig.value.server?.tts_services ?? {}
  for (const id of Object.keys(draft.value.server?.llm_services ?? {})) {
    if (!(id in diskLlm)) items.push(`新增 LLM 服务：${id}`)
  }
  for (const id of Object.keys(draft.value.server?.tts_services ?? {})) {
    if (!(id in diskTts)) items.push(`新增 TTS 服务：${id}`)
  }
  items.push(`Neuro 的 LLM：${draft.value.neuro_sama?.model || '未分配'}`)
  items.push(`Neuro 的 TTS：${ttsLabel(draft.value.neuro_sama?.tts ?? '')}`)
  const cb = draft.value.stream?.chatbot ?? {}
  items.push(
    cb.enabled
      ? `Chatbot：启用（${cb.model || '未分配模型'}）`
      : 'Chatbot：关闭',
  )
  return items
})

// ---------- 提交 ----------
async function commit() {
  if (!draft.value || committing.value) return
  committing.value = true
  commitError.value = ''
  try {
    await api('/setup/commit', {
      method: 'POST',
      headers: setupHeaders(),
      body: JSON.stringify({ key: setupKey.value, config: draft.value }),
    })
    // 成功后先停心跳（服务器已销毁安装密钥，再跳会报 410），再登录，再回首页。
    stopHeartbeat()
    const adminKey = draft.value.vedal?.auth_key ?? ''
    if (adminKey) {
      await fetch('/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ key: adminKey }),
      })
    }
    window.location.href = '/'
  } catch (e) {
    if (e instanceof ApiError && e.status === 400) {
      commitError.value = `配置校验失败：${detailText(e)}`
    } else if (e instanceof ApiError && e.status === 410) {
      commitError.value = RESTART_TEXT
      sessionDead.value = true
      stopHeartbeat()
    } else {
      commitError.value = detailText(e)
    }
    committing.value = false
  }
}
</script>

<style scoped>
.setup-root {
  min-height: 100dvh;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: 32px 16px;
  background: rgb(var(--v-theme-background));
}

.setup-card {
  width: 100%;
  max-width: 920px;
}
</style>
