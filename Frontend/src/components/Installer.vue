<template>
  <v-container>
    <v-card class="mx-auto">
      <v-img src="/assets/Nextgen.png" cover></v-img>
      <v-card-title>
        GTAV中配模组-正式版v1.2
      </v-card-title>

      <v-card-subtitle>
        只在GTAMODX和3DM发布，禁止倒卖和未授权的转载
      </v-card-subtitle>

      <v-slide-y-transition>
        <div v-if="operationStatus !== 'idle'">
          <v-divider></v-divider>
          <v-card-text>
            <v-alert border="start" variant="tonal" :color="operationStatus === 'failed' ? 'error' : 'grey'" class="log-container">
              <pre>{{ latestLog }}</pre>
            </v-alert>
            <v-progress-linear v-if="isInstalling" :model-value="progress" color="blue" height="10" striped rounded
              class="mb-4">
              <template v-slot:default="{ value }">
                <strong>{{ Math.round(value) }}%</strong>
              </template>
            </v-progress-linear>
          </v-card-text>
        </div>
      </v-slide-y-transition>

      <v-card-actions>
        <v-btn @click="showInfo = !showInfo">
          说明书
          <v-icon v-if="showInfo">mdi-chevron-up</v-icon>
          <v-icon v-else>mdi-chevron-down</v-icon>
        </v-btn>
        <v-select :model-value="selectedModules" @update:model-value="updateSelection"
          :disabled="isInstalling || choosingDirectory" :items="modules" :item-props="itemProps" item-title="name" label="安装配音内容"
          chips multiple density="compact" max-width="600px" class="select-container"></v-select>
        <v-spacer></v-spacer>

        <v-btn color="blue" :disabled="isInstalling || choosingDirectory" @click="chooseDirectory">
          选择游戏位置
          <v-tooltip activator="parent" location="top">{{ directory || 'GTA5.exe 或 GTA5_Enhanced.exe 所在文件夹' }}</v-tooltip>
        </v-btn>
        <v-btn color="orange" :disabled="isInstalling || choosingDirectory" @click="runOperation('install')">
          安装模组
          <v-tooltip activator="parent" id="install " location="top">一键自动安装所选配音内容</v-tooltip>
        </v-btn>
        <v-btn color="red" :disabled="isInstalling || choosingDirectory" @click="uninstallDialog = true">
          卸载模组
          <v-tooltip activator="parent" id="uninstall " location="top">自动卸载中配模组</v-tooltip>
        </v-btn>

      </v-card-actions>

      <!--      是否确定卸载的对话框-->
      <v-dialog v-model="uninstallDialog" width="700px">
        <v-card>
          <v-card-title>
            <span class="headline">确定要卸载模组吗？</span>
          </v-card-title>
          <v-card-text>
            <v-row>
              <v-col cols="12">
                <p>
                  注意：此操作将直接删除mods文件夹中所有包含中配的RPF文件，如果您有其他模组安装在这些RPF中也会被删除！ </p>
                <p>如果存在以上情况，建议您使用OpenIV或其他工具进行手动卸载。</p>
                <p>dinput8.dll、dsound.dll、OpenIV.asi、OpenRPF.asi等文件是mod加载器，请酌情手动删除。</p>
              </v-col>
            </v-row>
          </v-card-text>
          <v-card-actions>
            <v-spacer></v-spacer>
            <v-btn color="red" :disabled="isInstalling || choosingDirectory" @click="runOperation('uninstall')">确认卸载
            </v-btn>
            <v-btn color="blue" @click="uninstallDialog = false">取消</v-btn>
          </v-card-actions>
        </v-card>
      </v-dialog>


      <v-expand-transition>
        <div v-show="showInfo">
          <v-divider></v-divider>
          <v-card-text v-html="Info" class="markdown-body" style="font-size: small" />
        </div>
      </v-expand-transition>
    </v-card>

    <v-row id="Tomori">
      <v-col cols="12" sm="6" style="margin-top: 10px;">
        <v-card class="mx-auto pa-2" image="/assets/Bridge_view.png" subtitle="欢迎访问GTAV中配MOD官方网站" title="官网">
          <template v-slot:actions>
            <v-btn append-icon="mdi-chevron-right" color="red-lighten-2" text="官方网站" variant="outlined" block
              @click="GameVideo"></v-btn>
          </template>
        </v-card>
      </v-col>
      <v-col cols="12" sm="6" style="margin-top: 10px;">
        <v-card class="mx-auto pa-2" image="/assets/Ocean_Drive.png" subtitle="关注作者Cyber蝈蝈总，获取最新动态" title="B站频道">
          <template v-slot:actions>
            <v-btn append-icon="mdi-chevron-right" color="red-lighten-2" text="作者主页" variant="outlined" block
              @click="DownloadUrl"></v-btn>
          </template>
        </v-card>
      </v-col>
    </v-row>
  </v-container>
</template>
<style>
#Tomori .v-img__img--cover {
  opacity: 0.5;
}

.log-container pre {
  white-space: pre-wrap;
  word-wrap: break-word;
  margin: 0;
  font-family: monospace;
}

.v-progress-linear__content strong {
  color: white;
  text-shadow: 1px 1px 1px rgba(0, 0, 0, 0.5);
  font-size: 0.6rem;
}

.markdown-body {
  margin: 0 auto;
}

@media (max-width: 1000px) {
  .markdown-body {
    padding: 15px;
  }
}

.select-container {
  margin-top: 20px;
}
</style>
<script lang="ts">
import MarkdownIt from 'markdown-it';
import 'github-markdown-css';

type Status = 'idle' | 'running' | 'succeeded' | 'failed' | 'cancelled';
type InstallerApi = {
  get_directory(): Promise<string>;
  select_directory(): Promise<string>;
  install(modules: string[]): Promise<boolean>;
  uninstall(): Promise<boolean>;
  operation_status(): Promise<{ status: Status, progress: number, message: string }>;
};
const requiredModules = ['主角配音', '剧情配音'];

function installerApi() {
  const api = (window as Window & { pywebview?: { api?: InstallerApi } }).pywebview?.api;
  if (!api) throw new Error('安装器接口尚未就绪，请稍后再试');
  return api;
}

export default {
  data: () => ({
    showInfo: false,
    active: true,
    choosingDirectory: false,
    directory: '',
    isInstalling: false,
    operationStatus: 'idle' as Status,
    progress: 0,
    latestLog: '',
    pollTimer: null as number | null,
    Info: '',
    modules: [{
      name: '主角配音',
      tip: '[必选]真人配音，常见角色包括三主角在大世界中的触发式语音'
    },
    {
      name: '剧情配音',
      tip: '[必选]真人配音，部分前期剧情任务的语音、大世界事件'
    },
    {
      name: '周边汉化',
      tip: '[可选]真人配音，部分电视节目、部分剧情涉及贴图汉化。'
    },
    {
      name: '配套字幕',
      tip: '[推荐]剧情任务配音的定制字幕，增强版安装此项会导致乱码'
    },
    {
      name: 'NPC配音',
      tip: '[可选]AI配音，覆盖几乎所有路人NPC的语音(7万+条)，质量一般'
    }],
    selectedModules: [...requiredModules],
    uninstallDialog: false,
  }),
  async created() {
    try {
      const response = await fetch('/assets/GTA5中配MOD说明书.md');
      if (!response.ok) throw new Error('HTTP ' + response.status);
      this.Info = new MarkdownIt().render(await response.text())
        .replace(/<a href/g, '<a target="_blank" href');
    } catch (error) {
      console.error('加载 markdown 文件失败:', error);
      this.Info = '<p>加载信息失败，请检查说明文档是否存在</p>';
    }
  },
  mounted() {
    window.addEventListener('pywebviewready', this.readDirectory);
    if ((window as Window & { pywebview?: unknown }).pywebview) void this.readDirectory();
  },
  methods: {
    itemProps(item: { name: string, tip: string }) {
      return {
        title: item.name,
        subtitle: item.tip,
      };
    },
    DownloadUrl() {
      window.open('https://space.bilibili.com/37706580', '_blank');
    },
    GameVideo() {
      window.open('https://v-cn.gtamodx.com/', '_blank');
    },
    updateSelection(selection: string[]) {
      this.selectedModules = [...new Set([...requiredModules, ...selection])];
    },
    async readDirectory() {
      try {
        const directory = await installerApi().get_directory();
        if (this.active) this.directory = directory;
      } catch (error) {
        console.error(error);
      }
    },
    async chooseDirectory() {
      if (this.isInstalling || this.choosingDirectory) return;
      this.choosingDirectory = true;
      try {
        this.directory = await installerApi().select_directory();
      } catch (error) {
        this.showError(error);
      } finally {
        this.choosingDirectory = false;
      }
    },
    async runOperation(action: 'install' | 'uninstall') {
      if (this.isInstalling || this.choosingDirectory) return;
      this.uninstallDialog = false;
      this.isInstalling = true;
      this.operationStatus = 'running';
      this.progress = 0;
      this.latestLog = '正在启动操作…';
      try {
        const api = installerApi();
        if (action === 'install') await api.install(this.selectedModules);
        else await api.uninstall();
        await this.refreshOperation();
      } catch (error) {
        this.showError(error);
      }
    },
    async refreshOperation() {
      try {
        const operation = await installerApi().operation_status();
        if (!this.active) return;
        this.latestLog = operation.message;
        this.progress = operation.progress;
        this.operationStatus = operation.status;
        this.isInstalling = operation.status === 'running';
        if (this.isInstalling)
          this.pollTimer = window.setTimeout(() => void this.refreshOperation(), 500);
      } catch (error) {
        this.showError(error);
      }
    },
    showError(error: unknown) {
      this.isInstalling = false;
      this.operationStatus = 'failed';
      this.latestLog = error instanceof Error ? error.message : String(error);
    },
  },
  beforeUnmount() {
    this.active = false;
    window.removeEventListener('pywebviewready', this.readDirectory);
    if (this.pollTimer !== null) window.clearTimeout(this.pollTimer);
  },
};
</script>
