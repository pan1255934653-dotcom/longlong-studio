(function (global) {
  'use strict';

  var KIND_META = {
    text: {
      label: '文字',
      outLabel: '文字输出',
      running: '正在生成文字内容',
      placeholder: '描述剧情、画面或运镜…'
    },
    image: {
      label: '图片',
      outLabel: '画面输出',
      running: '正在绘制画面',
      placeholder: '描述景别、光线、构图与胶片质感，可附参考素材…'
    },
    video: {
      label: '视频',
      outLabel: '视频输出',
      running: '正在渲染镜头',
      placeholder: '描述主体动作、运镜节奏与光影变化，可附参考图或视频…'
    }
  };

  var ICONS = {
    history: '<rect x="3" y="4" width="18" height="16" rx="2"/><line x1="9" y1="4" x2="9" y2="20"/>',
    plus: '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
    close: '<line x1="6" y1="6" x2="18" y2="18"/><line x1="18" y1="6" x2="6" y2="18"/>',
    sliders: '<line x1="4" y1="7" x2="20" y2="7"/><circle cx="9" cy="7" r="2"/><line x1="4" y1="17" x2="20" y2="17"/><circle cx="15" cy="17" r="2"/>',
    text: '<line x1="5" y1="7" x2="19" y2="7"/><line x1="5" y1="12" x2="15" y2="12"/><line x1="5" y1="17" x2="12" y2="17"/>',
    image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="9.5" r="1.5"/><path d="M21 15l-4.5-4.5L7 20"/>',
    video: '<rect x="3" y="5" width="14" height="14" rx="2"/><path d="M17 10l4-2.5v9L17 14z"/>',
    attach: '<path d="M21 11.5l-8.4 8.4a5 5 0 0 1-7.1-7.1l9.2-9.2a3.3 3.3 0 0 1 4.7 4.7l-9.2 9.2a1.6 1.6 0 0 1-2.3-2.3l8.4-8.4"/>',
    send: '<line x1="12" y1="19" x2="12" y2="5"/><polyline points="6 11 12 5 18 11"/>',
    retry: '<path d="M20 11a8 8 0 1 0 2 5.3"/><polyline points="20 5 20 11 14 11"/>',
    reference: '<rect x="3" y="4" width="11" height="11" rx="2"/><path d="M10 15v3a2 2 0 0 0 2 2h7a2 2 0 0 0 2-2v-7a2 2 0 0 0-2-2h-3"/>',
    use: '<path d="M4 12h11"/><polyline points="11 7 16 12 11 17"/><path d="M20 5v14"/>',
    open: '<polyline points="14 4 20 4 20 10"/><polyline points="10 20 4 20 4 14"/><line x1="20" y1="4" x2="13.5" y2="10.5"/><line x1="4" y1="20" x2="10.5" y2="13.5"/>',
    alert: '<circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12.5"/><circle cx="12" cy="16" r="0.8" fill="currentColor"/>',
    frame: '<path d="M4 8V5h3M20 8V5h-3M4 16v3h3M20 16v3h-3"/><rect x="8" y="8" width="8" height="8" rx="1"/>'
  };

  function ico(name) {
    return (
      '<svg class="fg-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      (ICONS[name] || '') +
      '</svg>'
    );
  }

  function esc(val) {
    return String(val == null ? '' : val)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function safeUrl(url) {
    var s = String(url == null ? '' : url).trim();
    if (!s) return '';
    if (/^(javascript|vbscript):/i.test(s)) return '';
    if (/^data:/i.test(s) && !/^data:(image|video)\//i.test(s)) return '';
    return esc(s);
  }

  function normKind(kind) {
    return KIND_META[kind] ? kind : 'text';
  }

  function mediaLabel(kind) {
    return kind === 'video' ? '视频' : '图片';
  }

  function renderThumb(item, showVideoTag) {
    var url = safeUrl(item && item.url);
    var isVideo = item && item.kind === 'video';
    if (!url) {
      return ico(isVideo ? 'video' : 'image');
    }
    if (isVideo) {
      return (
        '<video src="' + url + '" muted playsinline preload="metadata"></video>' +
        (showVideoTag ? '<span class="fg-ref-kind">视频</span>' : '')
      );
    }
    return '<img src="' + url + '" alt="' + esc(item.name || '参考图') + '" loading="lazy" decoding="async">';
  }

  function renderTopBar(vm, activeThread) {
    var title = activeThread && activeThread.title ? activeThread.title : '新对话';
    var historyOpen = Boolean(vm.historyOpen);

    return (
      '<div class="fg-bar">' +
        '<div class="fg-bar-l">' +
          '<button type="button" class="fg-bar-btn' + (historyOpen ? ' is-active' : '') + '" ' +
            'data-fg-action="history" aria-expanded="' + (historyOpen ? 'true' : 'false') + '" ' +
            'aria-label="' + (historyOpen ? '收起历史对话' : '打开历史对话') + '">' +
            ico('history') + '<span>历史</span>' +
          '</button>' +
          '<span class="fg-bar-sep" aria-hidden="true"></span>' +
          '<p class="fg-bar-title" title="' + esc(title) + '">' + esc(title) + '</p>' +
        '</div>' +
        '<div class="fg-bar-r">' +
          '<button type="button" class="fg-bar-btn is-new" data-fg-action="new" aria-label="新建对话">' +
            ico('plus') + '<span>新对话</span>' +
          '</button>' +
        '</div>' +
      '</div>'
    );
  }

  function renderEmptyState(vm) {
    return (
      '<section class="fg-empty" aria-label="开始新对话">' +
        '<div class="fg-empty-head">' +
          '<div class="fg-empty-mark" aria-hidden="true">' + ico('frame') + '</div>' +
          '<h2 class="fg-empty-title">写下场次或镜头</h2>' +
        '</div>' +
        renderComposer(vm) +
      '</section>'
    );
  }

  function renderTurnRefs(refs) {
    if (!Array.isArray(refs) || !refs.length) return '';
    var items = refs.map(function (ref) {
      var name = (ref && ref.name) || (mediaLabel(ref && ref.kind) + '参考');
      return (
        '<div class="fg-uref" title="' + esc(name) + '">' +
          '<div class="fg-uref-thumb">' + renderThumb(ref, false) + '</div>' +
          '<span class="fg-uref-name">' + esc(name) + '</span>' +
        '</div>'
      );
    }).join('');
    return '<div class="fg-user-refs">' + items + '</div>';
  }

  function renderMediaGrid(mediaList) {
    if (!Array.isArray(mediaList) || !mediaList.length) return '';
    var multiClass = mediaList.length > 1 ? ' is-multi' : '';
    var cards = mediaList.map(function (m) {
      var id = esc(m && m.id);
      var url = safeUrl(m && m.url);
      var isVideo = m && m.kind === 'video';
      var label = mediaLabel(m && m.kind);
      var name = (m && m.name) || (label + '素材');
      var stageHtml = '';

      if (!url) {
        stageHtml = '<div class="fg-media-miss">素材地址暂不可用</div>';
      } else if (isVideo) {
        stageHtml =
          '<video class="fg-media-el is-video" src="' + url + '" controls playsinline preload="metadata"></video>';
      } else {
        stageHtml =
          '<button type="button" class="fg-media-trigger" data-fg-action="open" data-id="' + id + '" aria-label="查看' + esc(name) + '">' +
            '<img class="fg-media-el" src="' + url + '" alt="' + esc(name) + '" loading="lazy" decoding="async">' +
          '</button>';
      }

      return (
        '<figure class="fg-media-card" style="margin:0">' +
          '<div class="fg-media-stage">' + stageHtml + '</div>' +
          '<figcaption class="fg-media-foot">' +
            '<div class="fg-media-meta">' +
              '<span class="fg-tag is-muted">' + esc(label) + '</span>' +
              '<span class="fg-media-name" title="' + esc(name) + '">' + esc(name) + '</span>' +
            '</div>' +
            '<div class="fg-media-acts">' +
              '<button type="button" class="fg-mini-btn" data-fg-action="open" data-id="' + id + '">' +
                ico('open') + '<span>查看</span>' +
              '</button>' +
              '<button type="button" class="fg-mini-btn" data-fg-action="reference" data-id="' + id + '">' +
                ico('reference') + '<span>继续参考</span>' +
              '</button>' +
              '<button type="button" class="fg-mini-btn" data-fg-action="use" data-id="' + id + '">' +
                ico('use') + '<span>用到项目</span>' +
              '</button>' +
            '</div>' +
          '</figcaption>' +
        '</figure>'
      );
    }).join('');

    return '<div class="fg-media-grid' + multiClass + '">' + cards + '</div>';
  }

  function renderTurnOutput(turn) {
    var kind = normKind(turn && turn.kind);
    var meta = KIND_META[kind];
    var status = (turn && turn.status) || 'done';
    var hasText = Boolean(turn && turn.text && String(turn.text).trim());
    var hasMedia = Boolean(turn && Array.isArray(turn.media) && turn.media.length);
    var pipClass = 'fg-out-pip';
    var statusNote = '';
    var stateHtml = '';

    if (status === 'running') {
      pipClass += ' is-pulse';
      statusNote = '生成中';
      stateHtml =
        '<div class="fg-state is-running" role="status">' +
          '<div class="fg-state-body">' +
            '<div>' +
              '<div class="fg-state-title">' + esc(meta.running) + '…</div>' +
              '<div class="fg-state-sub">可切回其他对话或继续整理思路，结果会自动保留在此。</div>' +
            '</div>' +
          '</div>' +
        '</div>';
    } else if (status === 'queued') {
      pipClass += ' is-muted';
      statusNote = '排队中';
      stateHtml =
        '<div class="fg-state" role="status">' +
          '<div class="fg-state-body">' +
            '<div>' +
              '<div class="fg-state-title">已进入生成队列</div>' +
              '<div class="fg-state-sub">等待前序任务完成后自动开始。</div>' +
            '</div>' +
          '</div>' +
        '</div>';
    } else if (status === 'attention') {
      statusNote = turn.stateLabel;
      stateHtml = '<div class="fg-state"><div>' + esc(turn.error || turn.stateLabel) + '</div>' +
        '<button type="button" class="fg-mini-btn" data-fg-action="task" data-id="' + esc(turn.id) + '">' + esc(turn.taskLabel || '查看任务') + '</button></div>';
    } else if (status === 'draft') {
      pipClass += ' is-muted';
      statusNote = '草稿';
      stateHtml =
        '<div class="fg-state">' +
          '<div class="fg-state-body">' +
            '<div>' +
              '<div class="fg-state-title">暂存草稿</div>' +
              '<div class="fg-state-sub">可以继续提交这一轮。</div>' +
            '</div>' +
          '</div>' +
          '<button type="button" class="fg-mini-btn" data-fg-action="resume" data-id="' + esc(turn.id) + '">提交生成</button>' +
        '</div>';
    } else if (status === 'failed') {
      pipClass += ' is-danger';
      statusNote = '失败';
      var errMsg = (turn && turn.error) || '生成失败，请稍后重试。';
      stateHtml =
        '<div class="fg-state is-failed" role="alert">' +
          '<div class="fg-state-body">' +
            '<span class="fg-state-ico">' + ico('alert') + '</span>' +
            '<div>' +
              '<div class="fg-state-title">生成失败</div>' +
              '<div class="fg-state-sub">' + esc(errMsg) + '</div>' +
            '</div>' +
          '</div>' +
          (turn && turn.retried ? '<span class="fg-state-sub">已重试</span>' :
          '<button type="button" class="fg-retry-btn" data-fg-action="retry" data-id="' + esc(turn && turn.id) + '">' +
            ico('retry') + '<span>重试</span>' +
          '</button>') +
        '</div>';
    }

    var bodyHtml = '';
    if (hasText) {
      bodyHtml += '<div class="fg-text">' + esc(turn.text) + '</div>';
    }
    if (hasMedia) {
      bodyHtml += renderMediaGrid(turn.media);
    }
    if (status === 'done' && !hasText && !hasMedia) {
      bodyHtml = '<div class="fg-empty-res">本轮未返回可展示内容。</div>';
    }

    return (
      '<div class="fg-out">' +
        '<div class="fg-out-head">' +
          '<span class="' + pipClass + '" aria-hidden="true"></span>' +
          '<span>' + esc(meta.outLabel) + '</span>' +
          (statusNote ? '<span>· ' + esc(statusNote) + '</span>' : '') +
        '</div>' +
        stateHtml +
        bodyHtml +
      '</div>'
    );
  }

  function renderTurns(turns) {
    var html = turns.map(function (turn) {
      var kind = normKind(turn && turn.kind);
      var meta = KIND_META[kind];
      var prompt = (turn && turn.prompt) || '';
      return (
        '<article class="fg-turn" data-motion-key="fg-turn:' + esc((turn && turn.id) || '') + '">' +
          '<div class="fg-user">' +
            renderTurnRefs(turn && turn.references) +
            '<div class="fg-user-card">' +
              '<div class="fg-user-meta">' +
                '<span class="fg-tag">' + esc(meta.label) + '</span>' +
              '</div>' +
              '<p class="fg-user-text">' + esc(prompt || '（未填写描述，仅按参考素材生成）') + '</p>' +
            '</div>' +
          '</div>' +
          renderTurnOutput(turn) +
        '</article>'
      );
    }).join('');

    return '<div class="fg-turns">' + html + '</div>';
  }

  function renderAttachments(attachments) {
    if (!Array.isArray(attachments) || !attachments.length) return '';
    var items = attachments.map(function (a) {
      var id = esc(a && a.id);
      var name = (a && a.name) || (mediaLabel(a && a.kind) + '参考');
      return (
        '<div class="fg-ref" title="' + esc(name) + '">' +
          '<div class="fg-ref-thumb">' + renderThumb(a, true) + '</div>' +
          '<span class="fg-ref-name">' + esc(name) + '</span>' +
          '<button type="button" class="fg-ref-del" data-fg-action="remove" data-id="' + id + '" aria-label="移除' + esc(name) + '">' +
            ico('close') +
          '</button>' +
        '</div>'
      );
    }).join('');
    return '<div class="fg-refs">' + items + '</div>';
  }

  function renderPicker(label, field, items, value, placeholder) {
    const options = items.map(item => '<option value="' + esc(item.id) + '"' +
      (item.id === value ? ' selected' : '') + '>' + esc(item.name) + '</option>').join('');
    return '<label class="fg-picker"><span>' + label + '</span><select data-fg-' + field +
      ' aria-label="选择' + label + '"' + (items.length ? '' : ' disabled') + '>' +
      '<option value="">' + esc(placeholder) + '</option>' + options + '</select></label>';
  }

  function renderComposer(vm) {
    var activeKind = normKind(vm.kind);
    var meta = KIND_META[activeKind];
    var draft = vm.draft == null ? '' : String(vm.draft);
    var attachments = Array.isArray(vm.attachments) ? vm.attachments : [];
    var busy = Boolean(vm.busy);
    var canSend = !busy && vm.canGenerate !== false && Boolean(draft.trim());

    var kindButtons = ['text', 'image', 'video'].map(function (k) {
      var isAct = k === activeKind;
      return (
        '<button type="button" class="fg-kind-btn' + (isAct ? ' is-active' : '') + '" ' +
          'data-fg-action="kind" data-kind="' + k + '" ' +
          'aria-pressed="' + (isAct ? 'true' : 'false') + '" ' +
          'aria-label="切换到' + esc(KIND_META[k].label) + '生成">' +
          ico(k) + '<span>' + esc(KIND_META[k].label) + '</span>' +
        '</button>'
      );
    }).join('');

    return (
      '<div class="fg-dock">' +
        '<div class="fg-dock-inner">' +
          renderAttachments(attachments) +
          '<div class="fg-box">' +
            '<textarea class="fg-input" data-fg-input rows="2" aria-label="创作提示词输入" ' +
              'placeholder="' + esc(meta.placeholder) + '">' +
              esc(draft) +
            '</textarea>' +
            '<div class="fg-controls">' +
              '<div class="fg-controls-l">' +
                '<div class="fg-kinds" role="group" aria-label="生成类型">' + kindButtons + '</div>' +
                (typeof isAdmin === 'function' && !isAdmin()
                  ? (vm.canGenerate !== false ? '' : '<span class="fg-unavailable">这类生成还没设置好，请联系管理员</span>')
                  : renderPicker('模型', 'provider', vm.providers, vm.providerId, vm.providers.length ? '选择模型' : '暂无已配置模型') +
                    (vm.workflows.length ? renderPicker('工作流', 'workflow', vm.workflows, vm.workflowId, '选择工作流') : '')) +
                '<button type="button" class="fg-attach-btn" data-fg-action="attach" ' +
                  'aria-label="添加参考图片或视频' + (attachments.length ? '，已选' + attachments.length + '项' : '') + '">' +
                  ico('attach') +
                  '<span class="fg-attach-label">参考</span>' +
                  (attachments.length ? '<span class="fg-attach-count">' + attachments.length + '</span>' : '') +
                '</button>' +
              '</div>' +
              '<button type="button" class="fg-send' + (busy ? ' is-busy' : '') + '" ' +
                'data-fg-action="send" aria-label="' + (busy ? '正在生成中' : '发送并生成') + '"' +
                (!canSend ? ' disabled' : '') + (busy ? ' aria-busy="true"' : '') + '>' +
                (busy ? '<span class="fg-send-dot" aria-hidden="true"></span><span>生成中</span>' : ico('send') + '<span>生成</span>') +
              '</button>' +
            '</div>' +
          '</div>' +
        '</div>' +
      '</div>'
    );
  }

  function renderDrawer(vm) {
    var open = vm.pinnedHistory || vm.historyOpen;
    var threads = Array.isArray(vm.threads) ? vm.threads : [];
    var activeId = vm.activeId != null ? String(vm.activeId) : '';

    var listHtml = threads.length
      ? threads.map(function (t) {
          var id = t && t.id != null ? String(t.id) : '';
          var title = (t && t.title) || '未命名对话';
          var isAct = id !== '' && id === activeId;
          return (
            '<button type="button" class="fg-thread' + (isAct ? ' is-active' : '') + '" ' +
              'data-fg-action="thread" data-id="' + esc(id) + '" title="' + esc(title) + '" ' +
              (isAct ? 'aria-current="page"' : '') + '>' +
              '<span class="fg-thread-dot" aria-hidden="true"></span>' +
              '<span class="fg-thread-name">' + esc(title) + '</span>' +
            '</button>'
          );
        }).join('')
      : '<div class="fg-drawer-empty">当前项目还没有历史对话</div>';

    return (
      '<div class="fg-drawer-wrap' + (open ? ' is-open' : '') + '" ' +
        'aria-hidden="' + (open ? 'false' : 'true') + '"' + (open ? '' : ' inert') + '>' +
        '<div class="fg-backdrop" data-fg-action="close-history" aria-hidden="true"></div>' +
        '<aside class="fg-drawer" ' + (vm.pinnedHistory ? '' : 'role="dialog" aria-modal="true" ') + 'aria-label="历史对话">' +
          '<div class="fg-drawer-head">' +
            '<h3 class="fg-drawer-title">会话历史</h3>' +
            '<div class="fg-drawer-acts">' +
              '<button type="button" class="fg-icon-btn" data-fg-action="new" aria-label="新建对话" title="新建对话">' +
                ico('plus') +
              '</button>' +
              '<button type="button" class="fg-icon-btn" data-fg-action="close-history" aria-label="关闭历史对话">' +
                ico('close') +
              '</button>' +
            '</div>' +
          '</div>' +
          '<div class="fg-drawer-list">' + listHtml + '</div>' +
        '</aside>' +
      '</div>'
    );
  }

  function render(vm) {
    var data = vm && typeof vm === 'object' ? vm : {};
    var threads = Array.isArray(data.threads) ? data.threads : [];
    var turns = Array.isArray(data.turns) ? data.turns : [];
    var activeId = data.activeId != null ? String(data.activeId) : '';
    var isEmpty = turns.length === 0;
    var activeThread = null;

    for (var i = 0; i < threads.length; i++) {
      if (threads[i] && String(threads[i].id) === activeId) {
        activeThread = threads[i];
        break;
      }
    }

    return (
      '<div class="fg' + (isEmpty ? ' is-empty' : '') + '">' +
        renderTopBar(data, activeThread) +
        '<div class="fg-main">' +
          '<div class="fg-scroll" data-fg-scroll>' +
            '<div class="fg-stream">' +
              (isEmpty ? renderEmptyState(data) : renderTurns(turns)) +
            '</div>' +
          '</div>' +
          (isEmpty ? '' : renderComposer(data)) +
        '</div>' +
        renderDrawer(data) +
      '</div>'
    );
  }

  function renderLightbox(media) {
    var m = media && typeof media === 'object' ? media : {};
    var id = m.id != null ? String(m.id) : '';
    var isVideo = m.kind === 'video';
    var label = mediaLabel(m.kind);
    var name = m.name || (label + '素材');
    var url = safeUrl(m.url);
    var stageHtml = !url
      ? '<div class="fg-media-miss">素材地址暂不可用</div>'
      : isVideo
        ? '<video class="fg-lb-media" src="' + url + '" controls playsinline preload="metadata"></video>'
        : '<img class="fg-lb-media" src="' + url + '" alt="' + esc(name) + '">';

    return (
      '<div class="fg-lb">' +
        '<div class="fg-lb-head">' +
          '<div class="fg-lb-meta">' +
            '<span class="fg-tag is-muted">' + esc(label) + '</span>' +
            '<span class="fg-lb-name" title="' + esc(name) + '">' + esc(name) + '</span>' +
          '</div>' +
          '<div class="fg-lb-acts">' +
            (id
              ? '<button type="button" class="fg-mini-btn" data-fg-action="reference" data-id="' + esc(id) + '" aria-label="把这个素材带到输入框继续参考">' +
                  ico('reference') + '<span>继续参考</span>' +
                '</button>' +
                '<button type="button" class="fg-mini-btn" data-fg-action="use" data-id="' + esc(id) + '" aria-label="把这个素材用到项目的角色、场景或镜头">' +
                  ico('use') + '<span>用到项目</span>' +
                '</button>'
              : '') +
            '<button type="button" class="fg-icon-btn" data-fg-action="close-modal" aria-label="关闭预览">' +
              ico('close') +
            '</button>' +
          '</div>' +
        '</div>' +
        '<div class="fg-lb-stage">' + stageHtml + '</div>' +
      '</div>'
    );
  }

  global.FreeGenerationView = { render: render, renderLightbox: renderLightbox };
})(window);
