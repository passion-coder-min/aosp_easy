import os
import re
import argparse
from collections import defaultdict
try:
    from graphviz import Digraph
except ImportError:
    Digraph = None

# 解析bp文件，提取依赖信息
def parse_bp_file(bp_path):
    with open(bp_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # 移除注释
    content = re.sub(r'//.*', '', content)
    content = re.sub(r'/\*[\s\S]*?\*/', '', content, flags=re.MULTILINE)

    # 简单正则匹配，适用于常见bp结构
    module_pattern = re.compile(r'(\w+)\s*\{([\s\S]*?)\}', re.MULTILINE)
    keyval_pattern = re.compile(r'(\w+)\s*:\s*(\[[^\]]*\]|"[^"]*"|\w+)', re.MULTILINE)

    modules = []
    for m in module_pattern.finditer(content):
        mod_type = m.group(1)
        body = m.group(2)
        mod = {'type': mod_type}
        for kv in keyval_pattern.finditer(body):
            key = kv.group(1)
            val = kv.group(2).strip()
            if val.startswith('['):
                # 处理列表
                val = [v.strip().strip('"') for v in val[1:-1].split(',') if v.strip()]
            else:
                val = val.strip('"')
            mod[key] = val
        modules.append(mod)
    return modules

# 递归查找目录下所有bp文件
def find_bp_files(path):
    bp_files = []
    if os.path.isfile(path) and path.endswith('.bp'):
        bp_files.append(path)
    elif os.path.isdir(path):
        for root, _, files in os.walk(path):
            for f in files:
                if f.endswith('.bp'):
                    bp_files.append(os.path.join(root, f))
    return bp_files

# 构建依赖树
def build_dep_tree(modules):
    modules_by_name = {mod.get('name'): mod for mod in modules if 'name' in mod}
    tree = defaultdict(lambda: {'files': [], 'shared_libs': [], 'static_libs': [], 'default': None, 'type': None})

    def resolve_defaults(mod_name, visited):
        if mod_name in visited or mod_name not in modules_by_name:
            return {}
        visited.add(mod_name)
        
        mod = modules_by_name[mod_name]
        
        # 递归解析父defaults
        parent_props = {}
        if 'defaults' in mod:
            defaults_list = mod['defaults'] if isinstance(mod['defaults'], list) else [mod['defaults']]
            for default_name in defaults_list:
                props = resolve_defaults(default_name, visited)
                for key, value in props.items():
                    if isinstance(value, list):
                        if key not in parent_props:
                            parent_props[key] = []
                        parent_props[key].extend(value)
                    else:
                        parent_props[key] = value

        # 合并当前模块属性
        merged_props = parent_props
        for key, value in mod.items():
             if isinstance(value, list):
                if key not in merged_props:
                    merged_props[key] = []
                merged_props[key].extend(value)
             else:
                merged_props[key] = value
        
        return merged_props

    def resolve_references(props, visited_refs):
        # 递归解析冒号开头的引用
        for key in ['srcs', 'shared_libs', 'static_libs']:
            if key not in props:
                continue
            
            new_list = []
            for item in props[key]:
                if item.startswith(':'):
                    ref_name = item[1:]
                    if ref_name in visited_refs:
                        continue
                    visited_refs.add(ref_name)
                    
                    if ref_name in modules_by_name:
                        ref_props = resolve_defaults(ref_name, set())
                        ref_props = resolve_references(ref_props, visited_refs)
                        # 通常filegroup等引用是放在srcs里
                        if 'srcs' in ref_props:
                            new_list.extend(ref_props['srcs'])
                else:
                    new_list.append(item)
            props[key] = new_list
        return props

    for mod in modules:
        name = mod.get('name')
        if not name:
            continue

        # 1. 解析 defaults
        resolved_mod = resolve_defaults(name, set())
        # 2. 解析冒号引用
        resolved_mod = resolve_references(resolved_mod, set())
        
        if 'srcs' in resolved_mod:
            tree[name]['files'].extend(resolved_mod['srcs'] if isinstance(resolved_mod['srcs'], list) else [resolved_mod['srcs']])
        if 'shared_libs' in resolved_mod:
            tree[name]['shared_libs'].extend(resolved_mod['shared_libs'] if isinstance(resolved_mod['shared_libs'], list) else [resolved_mod['shared_libs']])
        if 'static_libs' in resolved_mod:
            tree[name]['static_libs'].extend(resolved_mod['static_libs'] if isinstance(resolved_mod['static_libs'], list) else [resolved_mod['static_libs']])
        
        # defaults 属性本身不再作为依赖，因为它已经被合并
        # if 'defaults' in resolved_mod:
        #     tree[name]['default'] = resolved_mod['defaults']

        tree[name]['type'] = resolved_mod.get('type')

    # 去重
    for name in tree:
        tree[name]['files'] = sorted(list(set(tree[name]['files'])))
        tree[name]['shared_libs'] = sorted(list(set(tree[name]['shared_libs'])))
        tree[name]['static_libs'] = sorted(list(set(tree[name]['static_libs'])))
        
    return tree

# 可视化依赖树
def visualize_dep_tree(tree, output_file, target=None):
    if Digraph is None:
        print('请先安装 graphviz: pip install graphviz')
        return
    dot = Digraph(comment='BP依赖树')
    dot.graph_attr['rankdir'] = 'LR'

    def add_module(mod):
        if mod not in tree:
            return
        
        info = tree[mod]
        dot.node(mod, mod)
        # 文件依赖分组
        if info['files']:
            file_group = f'{mod}_files'
            dot.node(file_group, '文件依赖', shape='folder', color='blue')
            dot.edge(mod, file_group, label='files')
            for f in info['files']:
                dot.node(f, f, shape='note', color='blue')
                dot.edge(file_group, f)
        # 动态库依赖分组
        if info['shared_libs']:
            shared_group = f'{mod}_shared_libs'
            dot.node(shared_group, '动态库依赖', shape='folder', color='red')
            dot.edge(mod, shared_group, label='shared_libs')
            for lib in info['shared_libs']:
                dot.node(lib, lib, shape='box', color='red')
                dot.edge(shared_group, lib)
        # 静态库依赖分组
        if info['static_libs']:
            static_group = f'{mod}_static_libs'
            dot.node(static_group, '静态库依赖', shape='folder', color='green')
            dot.edge(mod, static_group, label='static_libs')
            for lib in info['static_libs']:
                dot.node(lib, lib, shape='box', color='green')
                dot.edge(static_group, lib)
        
        # 依赖的库也作为节点加入，但不展开
        all_libs = info.get('shared_libs', []) + info.get('static_libs', [])
        for lib in all_libs:
            if lib not in tree: # 如果这个库没有在当前分析范围找到定义，则只作为一个节点
                 dot.node(lib, lib, shape='box')


    if target:
        if target in tree:
            add_module(target)
        else:
            print(f'未找到目标模块: {target}')
            return
    else:
        for mod in tree:
            add_module(mod)
            
    dot.render(output_file, view=True, format='png')
    print(f'依赖树已生成: {output_file}.png')

def main():
    parser = argparse.ArgumentParser(description='解析Android.bp依赖并生成树形图')
    parser.add_argument('bp_path', help='bp文件或目录路径')
    parser.add_argument('--output', default='bp_dep_tree', help='输出文件名(不带扩展名)')
    parser.add_argument('--target', help='只分析指定目标模块')
    args = parser.parse_args()

    bp_files = find_bp_files(args.bp_path)
    if not bp_files:
        print('未找到bp文件')
        return
    modules = []
    for bp in bp_files:
        modules.extend(parse_bp_file(bp))
    tree = build_dep_tree(modules)
    visualize_dep_tree(tree, args.output, target=args.target)

if __name__ == '__main__':
    main()
