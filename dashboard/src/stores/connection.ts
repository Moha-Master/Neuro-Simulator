import { defineStore } from 'pinia'
import pinia from '@/stores'

export interface ModuleHealth {
  url: string | null
  reachable: boolean
}

/**
 * 连接/健康检查 store。
 * dashboard 只与 vedal 模块通信（dashboard 由 vedal 静态托管，天然同域）；
 * 健康检查即 dashboard <-> vedal 的 GET /health，vedal 顺带报告各模块可达性。
 */
export const useConnectionStore = defineStore('connection', {
  state: () => ({
    isVedalConnected: false,
    modules: {} as Record<string, ModuleHealth>,
    lastCheckAt: null as string | null,
    error: '',
    /** vedal 已启用 auth_key：任一 API 返回 401 时置真，App.vue 弹出登录遮罩。 */
    authRequired: false,
    /** vedal 处于首次运行初始化（config 无 auth_key）：App 启动先跳 /setup。 */
    setupNeeded: false,
    /** 安装密钥状态：active / expired（仅 INIT 模式有值）。 */
    setupKeyState: null as 'active' | 'expired' | null,
    /** 已完成一次 /public/setup_state 探测。 */
    setupChecked: false,
    /** 当前在 setup 路由：抑制 401 登录遮罩、跳过健康轮询。 */
    inSetup: false,
  }),

  actions: {
    /**
     * 启动判定：先匿名读 /public/setup_state。
     * 网络错误按"已初始化"处理（维持旧行为，避免后端短暂不可达时把人锁进向导）。
     */
    async fetchSetupState(): Promise<'needed' | 'done'> {
      try {
        const resp = await fetch('/public/setup_state', {
          headers: { Accept: 'application/json' },
        })
        if (!resp.ok) return 'done'
        const data = await resp.json()
        this.setupChecked = true
        if (data?.initialized === false) {
          this.setupNeeded = true
          this.setupKeyState = data.key === 'expired' ? 'expired' : 'active'
          return 'needed'
        }
        this.setupNeeded = false
        this.setupKeyState = null
        return 'done'
      } catch {
        return 'done'
      }
    },

    async checkHealth() {
      // setup 向导期间不轮询管理面（INIT 模式下 /health 恒 401，会误触遮罩）。
      if (this.inSetup) return
      try {
        const resp = await fetch('/health', { headers: { Accept: 'application/json' } })
        if (resp.status === 401) {
          if (!this.inSetup) this.authRequired = true
          throw new Error('HTTP 401')
        }
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
        const data = await resp.json()
        this.isVedalConnected = data.status === 'ok'
        this.modules = data.modules || {}
        this.lastCheckAt = new Date().toLocaleString()
        this.error = ''
      } catch (e) {
        this.isVedalConnected = false
        this.error = e instanceof Error ? e.message : 'Unknown error'
      }
    },
  },
})

export class ApiError extends Error {
  status: number
  constructor(status: number, detail: string) {
    super(detail)
    this.status = status
  }
}

/**
 * 把 API/网络错误转成面向用户的友好文案。
 * 502 = vedal 代理无法到达目标模块（模块未运行/崩溃）；503 = 模块未配置地址。
 */
export function describeError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 502) return '目标模块未运行或不可达（请先启动该模块）'
    if (e.status === 503) return '目标模块未配置 host/port 或 external_url'
    return e.message
  }
  if (e instanceof TypeError && /fetch|network/i.test(e.message)) {
    return '网络请求失败（与 vedal 的连接已断开）'
  }
  return e instanceof Error ? e.message : 'Unknown error'
}

/** 与 vedal /manage 通信的通用 fetch 封装（同域相对路径）。 */
export async function api<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  const resp = await fetch(path, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
  })
  const text = await resp.text()
  let data: any = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = text
  }
  if (!resp.ok) {
    // 单 key 认证：任意受保护端点返回 401 → 置全局标志，App.vue 弹登录遮罩。
    // setup 向导/安装密钥端点的 401 是"密钥不对"，不是"需要登录"，不能抢遮罩。
    if (resp.status === 401) {
      const store = useConnectionStore(pinia)
      if (!store.inSetup && !path.startsWith('/setup/')) {
        store.authRequired = true
      }
    }
    const detail =
      data && typeof data === 'object' && 'detail' in data
        ? JSON.stringify((data as Record<string, any>).detail)
        : text || `HTTP ${resp.status}`
    throw new ApiError(resp.status, detail)
  }
  return data as T
}
