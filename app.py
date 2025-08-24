# app.py
from flask import Flask, render_template, request, jsonify, send_file
import sqlglot
from sqlglot import exp
import re
import pandas as pd
from io import BytesIO

app = Flask(__name__)

class SQLLineageParser:
    def __init__(self):
        self.lineage_data = {}
    
    def parse_sql(self, sql):
        """
        解析SQL语句，提取血缘关系
        """
        try:
            # 预处理：移除注释
            cleaned_sql = self._remove_comments(sql)
            
            # 格式化SQL
            formatted_sql = sqlglot.transpile(cleaned_sql, pretty=True)[0]
            
            # 解析SQL语句
            parsed = sqlglot.parse_one(cleaned_sql)
            
            # 根据SQL类型提取主要组件
            if isinstance(parsed, exp.Insert):
                # 处理INSERT语句
                target_table = self._extract_insert_target(parsed)
                select_parsed = parsed.expression
                select_fields = self._extract_select_fields(select_parsed)
                from_tables = self._extract_from_tables(select_parsed)
                where_fields = self._extract_where_fields(select_parsed)
                join_conditions = self._extract_join_conditions(select_parsed)
                group_by_fields = self._extract_group_by_fields(select_parsed)
                target_fields = self._extract_insert_target_fields(parsed)
                lineage = self._build_insert_lineage(target_table, target_fields, select_fields, from_tables, where_fields, join_conditions, group_by_fields)
            else:
                # 处理普通SELECT语句
                select_fields = self._extract_select_fields(parsed)
                from_tables = self._extract_from_tables(parsed)
                where_fields = self._extract_where_fields(parsed)
                join_conditions = self._extract_join_conditions(parsed)
                group_by_fields = self._extract_group_by_fields(parsed)
                target_fields = None
                lineage = self._build_select_lineage(select_fields, from_tables, where_fields, join_conditions, group_by_fields)
            
            return {
                'formatted_sql': formatted_sql,
                'select_fields': select_fields,
                'from_tables': from_tables,
                'where_fields': where_fields,
                'join_conditions': join_conditions,
                'group_by_fields': group_by_fields,
                'target_fields': target_fields,
                'target_table': target_table if isinstance(parsed, exp.Insert) else None,
                'lineage': lineage
            }
        except Exception as e:
            raise Exception(f"SQL解析错误: {str(e)}")
    
    def _remove_comments(self, sql):
        """
        移除SQL中的注释
        """
        # 移除多行注释 /* */
        sql = re.sub(r'/\*.*?\*/', '', sql, flags=re.DOTALL)
        # 移除单行注释 --
        sql = re.sub(r'--.*', '', sql)
        return sql
    
    def _extract_insert_target(self, parsed):
        """
        提取INSERT目标表
        """
        if isinstance(parsed.this, exp.Table):
            table = parsed.this
            table_name = table.name
            if table.db:
                table_name = f"{table.db}.{table_name}"
            return table_name
        return None
    
    def _extract_insert_target_fields(self, parsed):
        """
        提取INSERT目标表字段
        """
        target_fields = []
        
        # 检查是否有明确指定的字段列表
        if hasattr(parsed, 'columns') and parsed.columns:
            for column in parsed.columns:
                if isinstance(column, exp.Identifier):
                    target_fields.append(column.name)
        # 如果没有明确指定字段，则使用SELECT字段作为目标字段
        elif hasattr(parsed, 'expression'):
            select_fields = self._extract_select_fields(parsed.expression)
            for field in select_fields:
                target_fields.append(field['alias'])
                
        return target_fields
    
    def _extract_select_fields(self, parsed):
        """
        提取SELECT字段，包括函数中的字段
        """
        select_fields = []
        
        if not isinstance(parsed, exp.Select):
            return select_fields
            
        for expression in parsed.expressions:
            field_info = self._extract_field_info(expression)
            select_fields.append(field_info)
        
        return select_fields
    
    def _extract_field_info(self, expression):
        """
        递归提取字段信息，包括函数中的字段
        """
        if isinstance(expression, exp.Alias):
            # 处理带别名的字段
            alias_name = expression.alias
            original_fields = self._extract_fields_from_expression(expression.this)
            return {
                'alias': alias_name,
                'original': original_fields,
                'expression': str(expression.this)
            }
        else:
            # 处理不带别名的字段
            original_fields = self._extract_fields_from_expression(expression)
            # 生成别名（如果可能）
            alias_name = str(expression)
            if isinstance(expression, exp.Column):
                alias_name = expression.name
            elif isinstance(expression, exp.Star):
                alias_name = "*"
            
            return {
                'alias': alias_name,
                'original': original_fields,
                'expression': str(expression)
            }
    '''
    def _extract_fields_from_expression(self, expression):
        """
        从表达式中提取所有字段
        """
        fields = []
        
        # 递归遍历表达式中的所有列
        for column in expression.find_all(exp.Column):
            fields.append({
                'name': column.name,
                'table': column.table
            })
        
        # 如果没有找到列，则可能是常量或字面量
        if not fields:
            fields.append({
                'name': str(expression),
                'table': None
            })
            
        return fields
    '''
   
    def _extract_fields_from_expression(self, expression):
        """
        从表达式中提取所有字段
        """
        fields = []
        for column in expression.find_all(exp.Column):
            # 只添加唯一的字段（避免重复）
            field_exists = False
            for existing_field in fields:
                if existing_field['name'] == column.name and existing_field['table'] == column.table:
                    field_exists = True
                    break
            if not field_exists:
                fields.append({
                    'name': column.name,
                    'table': column.table
                })
             # 如果没有找到列，则可能是常量或字面量
        if not fields:
            # 检查是否是简单的列引用（不是复杂表达式）
            if isinstance(expression, exp.Column):
                fields.append({
                    'name': expression.name,
                    'table': expression.table
                })
            else:
                fields.append({
                     'name': str(expression),
                     'table': None
                    }) 
        
        return fields

    def _extract_from_tables(self, parsed):
        """
        提取FROM表，包括表别名映射
        """
        from_tables = []
        table_alias_map = {}  # 存储表名到别名的映射
        
        # 获取FROM子句
        from_clause = parsed.args.get('from')
        if not from_clause:
            return from_tables, table_alias_map
            
        # 遍历FROM子句中的表
        for table in from_clause.find_all(exp.Table):
            table_info = {
                'name': table.name,
                'db': table.db,
                'alias': table.alias
            }
            from_tables.append(table_info)
            
            # 建立表名和别名的映射关系
            full_table_name = table.name
            if table.db:
                full_table_name = f"{table.db}.{table.name}"
                
            # 表的实际名称作为key
            table_alias_map[full_table_name] = full_table_name
            
            # 如果有别名，也建立别名到实际表名的映射
            if table.alias:
                table_alias_map[table.alias] = full_table_name
                
        return from_tables, table_alias_map
    
    def _extract_where_fields(self, parsed):
        """
        提取WHERE条件中的字段
        """
        where_fields = []
        
        # 获取WHERE子句
        where_clause = parsed.args.get('where')
        if not where_clause:
            return where_fields
            
        # 遍历WHERE子句中的字段
        for column in where_clause.find_all(exp.Column):
            field_info = {
                'name': column.name,
                'table': column.table
            }
            where_fields.append(field_info)
        
        return where_fields
    
    def _extract_group_by_fields(self, parsed):
        """
        提取GROUP BY子句中的字段
        """
        group_by_fields = []
        
        # 获取GROUP BY子句
        group_by_clause = parsed.args.get('group')
        if not group_by_clause:
            return group_by_fields
            
        # 遍历GROUP BY子句中的字段
        for expression in group_by_clause.expressions:
            if isinstance(expression, exp.Column):
                field_info = {
                    'name': expression.name,
                    'table': expression.table
                }
                group_by_fields.append(field_info)
            elif isinstance(expression, exp.Star):
                # 处理*通配符
                group_by_fields.append({
                    'name': '*',
                    'table': None
                })
        
        return group_by_fields
    
    def _extract_join_conditions(self, parsed):
        """
        提取JOIN条件，区分JOIN类型
        """
        join_conditions = []
        
        # 获取JOIN子句
        joins = parsed.args.get('joins')
        if not joins:
            return join_conditions
            
        for join in joins:
            # 确定JOIN类型
            join_type = "JOIN"
            # 通过类名确定JOIN类型
            join_class_name = join.__class__.__name__
            if 'Inner' in join_class_name:
                join_type = "INNER JOIN"
            elif 'Left' in join_class_name:
                join_type = "LEFT JOIN"
            elif 'Right' in join_class_name:
                join_type = "RIGHT JOIN"
            elif 'Full' in join_class_name:
                join_type = "FULL JOIN"
            elif 'Cross' in join_class_name:
                join_type = "CROSS JOIN"
            
            join_info = {
                'type': join_type,
                'table': None,
                'conditions': []
            }
            
            # 获取JOIN的表
            if join.this and isinstance(join.this, exp.Table):
                table = join.this
                table_info = {
                    'name': table.name,
                    'db': table.db,
                    'alias': table.alias
                }
                join_info['table'] = table_info
            
            # 获取JOIN条件
            if join.args.get('on'):
                on_condition = join.args['on']
                for column in on_condition.find_all(exp.Column):
                    condition_info = {
                        'name': column.name,
                        'table': column.table
                    }
                    join_info['conditions'].append(condition_info)
            
            join_conditions.append(join_info)
        
        return join_conditions
    
    def _build_select_lineage(self, select_fields, from_tables_data, where_fields, join_conditions, group_by_fields):
        """
        构建SELECT语句的血缘关系图
        """
        # 解包from_tables_data
        from_tables, table_alias_map = from_tables_data
        
        lineage = {
            'nodes': [],
            'edges': []
        }
        
        # 添加SELECT来源表节点（包含别名信息）
        table_nodes = {}
        for table_info in from_tables:
            table_name = table_info['name']
            if table_info['db']:
                table_name = f"{table_info['db']}.{table_name}"
            
            # 如果有别名，显示为"表名 as 别名"
            display_name = table_name
            if table_info['alias']:
                display_name = f"{table_name} as {table_info['alias']}"
                
            node_id = f'select_table_{table_name}'
            table_nodes[table_name] = node_id
            lineage['nodes'].append({
                'id': node_id,
                'label': display_name,
                'type': 'select_source_table'
            })
        
        # 添加SELECT来源字段节点
        field_nodes = {}
        for field in select_fields:
            alias_name = field['alias']
            for orig_field in field['original']:
                if orig_field['name']:
                    field_name = orig_field['name']
                    field_table = orig_field['table']
                    
                    # 处理表别名
                    actual_table_name = None
                    if field_table:
                        if field_table in table_alias_map:
                            actual_table_name = table_alias_map[field_table]
                        else:
                            actual_table_name = field_table
                    
                    # 创建字段节点ID
                    if actual_table_name:
                        field_id = f'select_field_{actual_table_name}.{field_name}'
                        field_label = f"{actual_table_name}.{field_name}"
                    else:
                        field_id = f'select_field_{field_name}'
                        field_label = field_name
                    
                    # 避免重复添加节点
                    if field_id not in field_nodes:
                        field_nodes[field_id] = field_id
                        lineage['nodes'].append({
                            'id': field_id,
                            'label': field_label,
                            'type': 'select_source_field'
                        })
        
        # 添加JOIN表节点
        join_table_nodes = {}
        for join in join_conditions:
            if join['table']:
                table_name = join['table']['name']
                if join['table']['db']:
                    table_name = f"{join['table']['db']}.{table_name}"
                
                # 如果有别名，显示为"表名 as 别名"
                display_name = table_name
                if join['table']['alias']:
                    display_name = f"{table_name} as {join['table']['alias']}"
                
                node_id = f'join_table_{table_name}'
                join_table_nodes[table_name] = node_id
                lineage['nodes'].append({
                    'id': node_id,
                    'label': display_name,
                    'type': 'join_table',
                    'join_type': join['type']
                })
        
        # 添加JOIN字段节点
        join_field_nodes = {}
        for join in join_conditions:
            for condition_info in join['conditions']:
                condition_name = condition_info['name']
                condition_table = condition_info['table']
                
                # 处理表别名
                actual_table_name = None
                if condition_table:
                    if condition_table in table_alias_map:
                        actual_table_name = table_alias_map[condition_table]
                    else:
                        actual_table_name = condition_table
                
                # 创建字段节点ID
                if actual_table_name:
                    field_id = f'join_field_{actual_table_name}.{condition_name}'
                    field_label = f"{actual_table_name}.{condition_name}"
                else:
                    field_id = f'join_field_{condition_name}'
                    field_label = condition_name
                
                # 避免重复添加节点
                if field_id not in join_field_nodes:
                    join_field_nodes[field_id] = field_id
                    lineage['nodes'].append({
                        'id': field_id,
                        'label': field_label,
                        'type': 'join_field'
                    })
        
        # 添加WHERE表节点
        where_table_nodes = {}
        for field_info in where_fields:
            field_table = field_info['table']
            if field_table:
                # 处理表别名
                actual_table_name = None
                if field_table in table_alias_map:
                    actual_table_name = table_alias_map[field_table]
                else:
                    actual_table_name = field_table
                
                if actual_table_name and actual_table_name not in where_table_nodes:
                    # 如果有别名，显示为"表名 as 别名"
                    table_info = next((t for t in from_tables if 
                                      (t['db'] and f"{t['db']}.{t['name']}" == actual_table_name) or 
                                      (not t['db'] and t['name'] == actual_table_name)), None)
                    
                    display_name = actual_table_name
                    if table_info and table_info['alias']:
                        display_name = f"{actual_table_name} as {table_info['alias']}"
                    
                    node_id = f'where_table_{actual_table_name}'
                    where_table_nodes[actual_table_name] = node_id
                    lineage['nodes'].append({
                        'id': node_id,
                        'label': display_name,
                        'type': 'where_source_table'
                    })
        
        # 添加WHERE字段节点
        where_field_nodes = {}
        for field_info in where_fields:
            field_name = field_info['name']
            field_table = field_info['table']
            
            # 处理表别名
            actual_table_name = None
            if field_table:
                if field_table in table_alias_map:
                    actual_table_name = table_alias_map[field_table]
                else:
                    actual_table_name = field_table
            
            # 创建字段节点ID
            if actual_table_name:
                field_id = f'where_field_{actual_table_name}.{field_name}'
                field_label = f"{actual_table_name}.{field_name}"
            else:
                field_id = f'where_field_{field_name}'
                field_label = field_name
            
            # 避免重复添加节点
            if field_id not in where_field_nodes:
                where_field_nodes[field_id] = field_id
                lineage['nodes'].append({
                    'id': field_id,
                    'label': field_label,
                    'type': 'where_field'
                })
        
        # 添加GROUP BY字段节点
        group_by_field_nodes = {}
        for field_info in group_by_fields:
            field_name = field_info['name']
            field_table = field_info['table']
            
            # 处理表别名
            actual_table_name = None
            if field_table:
                if field_table in table_alias_map:
                    actual_table_name = table_alias_map[field_table]
                else:
                    actual_table_name = field_table
            
            # 创建字段节点ID
            if actual_table_name:
                field_id = f'group_by_field_{actual_table_name}.{field_name}'
                field_label = f"{actual_table_name}.{field_name}"
            else:
                field_id = f'group_by_field_{field_name}'
                field_label = field_name
            
            # 避免重复添加节点
            if field_id not in group_by_field_nodes:
                group_by_field_nodes[field_id] = field_id
                lineage['nodes'].append({
                    'id': field_id,
                    'label': field_label,
                    'type': 'group_by_field'
                })
        
        # 添加边关系 - 字段血缘关系
        for field in select_fields:
            alias_name = field['alias']
            for orig_field in field['original']:
                if orig_field['name']:
                    field_name = orig_field['name']
                    field_table = orig_field['table']
                    
                    # 处理表别名
                    actual_table_name = None
                    if field_table:
                        if field_table in table_alias_map:
                            actual_table_name = table_alias_map[field_table]
                        else:
                            actual_table_name = field_table
                    
                    # 创建字段节点ID
                    if actual_table_name:
                        source_field_id = f'select_field_{actual_table_name}.{field_name}'
                    else:
                        source_field_id = f'select_field_{field_name}'
                    
                    # 添加字段到字段的血缘关系
                    if source_field_id in field_nodes:
                        # 创建目标字段节点（SELECT结果中的字段）
                        result_field_id = f'select_result_{alias_name}'
                        if result_field_id not in field_nodes:
                            field_nodes[result_field_id] = result_field_id
                            lineage['nodes'].append({
                                'id': result_field_id,
                                'label': alias_name,
                                'type': 'select_source_field',
                                'expression': field['expression']
                            })
                        
                        lineage['edges'].append({
                            'from': source_field_id,
                            'to': result_field_id,
                            'type': 'field_lineage'
                        })
        
        return lineage
    
    '''
    def _build_insert_lineage(self, target_table, target_fields, select_fields, from_tables_data, where_fields, join_conditions, group_by_fields):
        """
        构建INSERT语句的血缘关系图
        """
        # 解包from_tables_data
        from_tables, table_alias_map = from_tables_data
        
        lineage = {
            'nodes': [],
            'edges': []
        }
        
        # 添加源表节点（包含别名信息）
        table_nodes = {}
        for table_info in from_tables:
            table_name = table_info['name']
            if table_info['db']:
                table_name = f"{table_info['db']}.{table_name}"
            
            # 如果有别名，显示为"表名 as 别名"
            display_name = table_name
            if table_info['alias']:
                display_name = f"{table_name} as {table_info['alias']}"
                
            node_id = f'source_table_{table_name}'
            table_nodes[table_name] = node_id
            lineage['nodes'].append({
                'id': node_id,
                'label': display_name,
                'type': 'select_source_table'
            })
        
        # 添加源字段节点（正确归集字段到对应表）
        field_nodes = {}
        for field in select_fields:
            alias_name = field['alias']
            for orig_field in field['original']:
                if orig_field['name']:
                    field_name = orig_field['name']
                    field_table = orig_field['table']
                    
                    # 处理表别名，确保字段正确归属到对应表
                    actual_table_name = None
                    if field_table:
                        if field_table in table_alias_map:
                            actual_table_name = table_alias_map[field_table]
                        else:
                            actual_table_name = field_table
                    
                    # 创建字段节点ID
                    if actual_table_name:
                        field_id = f'source_field_{actual_table_name}.{field_name}'
                        field_label = f"{actual_table_name}.{field_name}"
                    else:
                        field_id = f'source_field_{field_name}'
                        field_label = field_name
                    
                    # 避免重复添加节点
                    if field_id not in field_nodes:
                        field_nodes[field_id] = field_id
                        lineage['nodes'].append({
                            'id': field_id,
                            'label': field_label,
                            'type': 'select_source_field'
                        })
        
        # 添加JOIN表节点
        join_table_nodes = {}
        for join in join_conditions:
            if join['table']:
                table_name = join['table']['name']
                if join['table']['db']:
                    table_name = f"{join['table']['db']}.{table_name}"
                
                # 如果有别名，显示为"表名 as 别名"
                display_name = table_name
                if join['table']['alias']:
                    display_name = f"{table_name} as {join['table']['alias']}"
                
                node_id = f'join_table_{table_name}'
                join_table_nodes[table_name] = node_id
                lineage['nodes'].append({
                    'id': node_id,
                    'label': display_name,
                    'type': 'join_table',
                    'join_type': join['type']
                })
        
        # 添加JOIN字段节点
        join_field_nodes = {}
        for join in join_conditions:
            for condition_info in join['conditions']:
                condition_name = condition_info['name']
                condition_table = condition_info['table']
                
                # 处理表别名
                actual_table_name = None
                if condition_table:
                    if condition_table in table_alias_map:
                        actual_table_name = table_alias_map[condition_table]
                    else:
                        actual_table_name = condition_table
                
                # 创建字段节点ID
                if actual_table_name:
                    field_id = f'join_field_{actual_table_name}.{condition_name}'
                    field_label = f"{actual_table_name}.{condition_name}"
                else:
                    field_id = f'join_field_{condition_name}'
                    field_label = condition_name
                
                # 避免重复添加节点
                if field_id not in join_field_nodes:
                    join_field_nodes[field_id] = field_id
                    lineage['nodes'].append({
                        'id': field_id,
                        'label': field_label,
                        'type': 'join_field'
                    })
        
        # 添加WHERE表节点
        where_table_nodes = {}
        for field_info in where_fields:
            field_table = field_info['table']
            if field_table:
                # 处理表别名
                actual_table_name = None
                if field_table in table_alias_map:
                    actual_table_name = table_alias_map[field_table]
                else:
                    actual_table_name = field_table
                
                if actual_table_name and actual_table_name not in where_table_nodes:
                    # 如果有别名，显示为"表名 as 别名"
                    table_info = next((t for t in from_tables if 
                                      (t['db'] and f"{t['db']}.{t['name']}" == actual_table_name) or 
                                      (not t['db'] and t['name'] == actual_table_name)), None)
                    
                    display_name = actual_table_name
                    if table_info and table_info['alias']:
                        display_name = f"{actual_table_name} as {table_info['alias']}"
                    
                    node_id = f'where_table_{actual_table_name}'
                    where_table_nodes[actual_table_name] = node_id
                    lineage['nodes'].append({
                        'id': node_id,
                        'label': display_name,
                        'type': 'where_source_table'
                    })
        
        # 添加WHERE字段节点
        where_field_nodes = {}
        for field_info in where_fields:
            field_name = field_info['name']
            field_table = field_info['table']
            
            # 处理表别名
            actual_table_name = None
            if field_table:
                if field_table in table_alias_map:
                    actual_table_name = table_alias_map[field_table]
                else:
                    actual_table_name = field_table
            
            # 创建字段节点ID
            if actual_table_name:
                field_id = f'where_field_{actual_table_name}.{field_name}'
                field_label = f"{actual_table_name}.{field_name}"
            else:
                field_id = f'where_field_{field_name}'
                field_label = field_name
            
            # 避免重复添加节点
            if field_id not in where_field_nodes:
                where_field_nodes[field_id] = field_id
                lineage['nodes'].append({
                    'id': field_id,
                    'label': field_label,
                    'type': 'where_field'
                })
        
        # 添加GROUP BY字段节点
        group_by_field_nodes = {}
        for field_info in group_by_fields:
            field_name = field_info['name']
            field_table = field_info['table']
            
            # 处理表别名
            actual_table_name = None
            if field_table:
                if field_table in table_alias_map:
                    actual_table_name = table_alias_map[field_table]
                else:
                    actual_table_name = field_table
            
            # 创建字段节点ID
            if actual_table_name:
                field_id = f'group_by_field_{actual_table_name}.{field_name}'
                field_label = f"{actual_table_name}.{field_name}"
            else:
                field_id = f'group_by_field_{field_name}'
                field_label = field_name
            
            # 避免重复添加节点
            if field_id not in group_by_field_nodes:
                group_by_field_nodes[field_id] = field_id
                lineage['nodes'].append({
                    'id': field_id,
                    'label': field_label,
                    'type': 'group_by_field'
                })
        
        # 添加目标表节点
        if target_table:
            lineage['nodes'].append({
                'id': f'target_table_{target_table}',
                'label': target_table,
                'type': 'target_table'
            })
        
        # 添加目标字段节点（确保目标字段放在目标表中）
        if target_fields:
            for i, field_name in enumerate(target_fields):
                target_field_id = f'target_field_{field_name}'
                # 避免重复添加目标字段节点
                if not any(node['id'] == target_field_id for node in lineage['nodes']):
                    lineage['nodes'].append({
                        'id': target_field_id,
                        'label': field_name,
                        'type': 'target_field'
                    })
                
                # 添加源字段到目标字段的血缘关系
                if i < len(select_fields):
                    source_field = select_fields[i]
                    source_alias = source_field['alias']
                    
                    # 查找源字段节点
                    source_field_id = None
                    for node in lineage['nodes']:
                        if node['type'] == 'select_source_field' and node['label'].endswith(f'.{source_alias}'):
                            source_field_id = node['id']
                            break
                    
                    # 如果没找到，尝试通过别名映射查找
                    if not source_field_id:
                        for node in lineage['nodes']:
                            if node['type'] == 'select_source_field':
                                # 检查节点标签是否与源字段别名匹配
                                if node.get('label') == source_alias:
                                    source_field_id = node['id']
                                    break
                    
                    if source_field_id:
                        # 避免重复添加边
                        edge_exists = any(
                            edge['from'] == source_field_id and edge['to'] == target_field_id
                            for edge in lineage['edges']
                        )
                        if not edge_exists:
                            lineage['edges'].append({
                                'from': source_field_id,
                                'to': target_field_id,
                                'type': 'field_lineage'
                            })
        
        # 目标字段到目标表的关系
        if target_table and target_fields:
            for field_name in target_fields:
                target_field_id = f'target_field_{field_name}'
                target_table_id = f'target_table_{target_table}'
                # 避免重复添加边
                edge_exists = any(
                    edge['from'] == target_field_id and edge['to'] == target_table_id
                    for edge in lineage['edges']
                )
                if not edge_exists:
                    lineage['edges'].append({
                        'from': target_field_id,
                        'to': target_table_id,
                        'type': 'target_field_target'
                    })
        
        return lineage
'''
    def _build_insert_lineage(self, target_table, target_fields, select_fields, from_tables_data, where_fields, join_conditions, group_by_fields):
        """
        构建INSERT语句的血缘关系图
        """
        # 解包from_tables_data
        from_tables, table_alias_map = from_tables_data
    
        lineage = {
            'nodes': [],
            'edges': []
        }
        
        # 添加源表节点（包含别名信息）
        table_nodes = {}
        for table_info in from_tables:
            table_name = table_info['name']
            if table_info['db']:
                table_name = f"{table_info['db']}.{table_name}"
            
            # 如果有别名，显示为"表名 as 别名"
            display_name = table_name
            if table_info['alias']:
                display_name = f"{table_name} as {table_info['alias']}"
                
            node_id = f'source_table_{table_name}'
            table_nodes[table_name] = node_id
            lineage['nodes'].append({
                'id': node_id,
                'label': display_name,
                'type': 'select_source_table'
            })
        
        # 添加源字段节点（正确归集字段到对应表）
        field_nodes = {}
        for field in select_fields:
            alias_name = field['alias']
            for orig_field in field['original']:
                if orig_field['name']:
                    field_name = orig_field['name']
                    field_table = orig_field['table']
                    
                    # 处理表别名，确保字段正确归属到对应表
                    actual_table_name = None
                    if field_table:
                        if field_table in table_alias_map:
                            actual_table_name = table_alias_map[field_table]
                        else:
                            actual_table_name = field_table
                    
                    # 创建字段节点ID
                    if actual_table_name:
                        field_id = f'source_field_{actual_table_name}.{field_name}'
                        field_label = f"{actual_table_name}.{field_name}"
                    else:
                        field_id = f'source_field_{field_name}'
                        field_label = field_name
                    
                    # 避免重复添加节点
                    if field_id not in field_nodes:
                        field_nodes[field_id] = field_id
                        lineage['nodes'].append({
                            'id': field_id,
                            'label': field_label,
                            'type': 'select_source_field'
                        })
        
        # 添加JOIN表节点
        join_table_nodes = {}
        for join in join_conditions:
            if join['table']:
                table_name = join['table']['name']
                if join['table']['db']:
                    table_name = f"{join['table']['db']}.{table_name}"
                
                # 如果有别名，显示为"表名 as 别名"
                display_name = table_name
                if join['table']['alias']:
                    display_name = f"{table_name} as {join['table']['alias']}"
                
                node_id = f'join_table_{table_name}'
                join_table_nodes[table_name] = node_id
                lineage['nodes'].append({
                    'id': node_id,
                    'label': display_name,
                    'type': 'join_table',
                    'join_type': join['type']
                })
        
        # 添加JOIN字段节点
        join_field_nodes = {}
        for join in join_conditions:
            for condition_info in join['conditions']:
                condition_name = condition_info['name']
                condition_table = condition_info['table']
                
                # 处理表别名
                actual_table_name = None
                if condition_table:
                    if condition_table in table_alias_map:
                        actual_table_name = table_alias_map[condition_table]
                    else:
                        actual_table_name = condition_table
                
                # 创建字段节点ID
                if actual_table_name:
                    field_id = f'join_field_{actual_table_name}.{condition_name}'
                    field_label = f"{actual_table_name}.{condition_name}"
                else:
                    field_id = f'join_field_{condition_name}'
                    field_label = condition_name
                
                # 避免重复添加节点
                if field_id not in join_field_nodes:
                    join_field_nodes[field_id] = field_id
                    lineage['nodes'].append({
                        'id': field_id,
                        'label': field_label,
                        'type': 'join_field'
                    })
        
        # 添加WHERE表节点
        where_table_nodes = {}
        for field_info in where_fields:
            field_table = field_info['table']
            if field_table:
                # 处理表别名
                actual_table_name = None
                if field_table in table_alias_map:
                    actual_table_name = table_alias_map[field_table]
                else:
                    actual_table_name = field_table
                
                if actual_table_name and actual_table_name not in where_table_nodes:
                    # 如果有别名，显示为"表名 as 别名"
                    table_info = next((t for t in from_tables if 
                                    (t['db'] and f"{t['db']}.{t['name']}" == actual_table_name) or 
                                    (not t['db'] and t['name'] == actual_table_name)), None)
                    
                    display_name = actual_table_name
                    if table_info and table_info['alias']:
                        display_name = f"{actual_table_name} as {table_info['alias']}"
                    
                    node_id = f'where_table_{actual_table_name}'
                    where_table_nodes[actual_table_name] = node_id
                    lineage['nodes'].append({
                        'id': node_id,
                        'label': display_name,
                        'type': 'where_source_table'
                    })
        
        # 添加WHERE字段节点
        where_field_nodes = {}
        for field_info in where_fields:
            field_name = field_info['name']
            field_table = field_info['table']
            
            # 处理表别名
            actual_table_name = None
            if field_table:
                if field_table in table_alias_map:
                    actual_table_name = table_alias_map[field_table]
                else:
                    actual_table_name = field_table
            
            # 创建字段节点ID
            if actual_table_name:
                field_id = f'where_field_{actual_table_name}.{field_name}'
                field_label = f"{actual_table_name}.{field_name}"
            else:
                field_id = f'where_field_{field_name}'
                field_label = field_name
            
            # 避免重复添加节点
            if field_id not in where_field_nodes:
                where_field_nodes[field_id] = field_id
                lineage['nodes'].append({
                    'id': field_id,
                    'label': field_label,
                    'type': 'where_field'
                })
        
        # 添加GROUP BY字段节点
        group_by_field_nodes = {}
        for field_info in group_by_fields:
            field_name = field_info['name']
            field_table = field_info['table']
            
            # 处理表别名
            actual_table_name = None
            if field_table:
                if field_table in table_alias_map:
                    actual_table_name = table_alias_map[field_table]
                else:
                    actual_table_name = field_table
            
            # 创建字段节点ID
            if actual_table_name:
                field_id = f'group_by_field_{actual_table_name}.{field_name}'
                field_label = f"{actual_table_name}.{field_name}"
            else:
                field_id = f'group_by_field_{field_name}'
                field_label = field_name
            
            # 避免重复添加节点
            if field_id not in group_by_field_nodes:
                group_by_field_nodes[field_id] = field_id
                lineage['nodes'].append({
                    'id': field_id,
                    'label': field_label,
                    'type': 'group_by_field'
                })
        
        # 添加目标表节点
        if target_table:
            lineage['nodes'].append({
                'id': f'target_table_{target_table}',
                'label': target_table,
                'type': 'target_table'
            })
        
        # 添加目标字段节点（确保目标字段放在目标表中）
        if target_fields:
            for i, field_name in enumerate(target_fields):
                target_field_id = f'target_field_{field_name}'
                # 避免重复添加目标字段节点
                if not any(node['id'] == target_field_id for node in lineage['nodes']):
                    lineage['nodes'].append({
                        'id': target_field_id,
                        'label': field_name,
                        'type': 'target_field'
                    })
                
                # 添加源字段到目标字段的血缘关系
                if i < len(select_fields):
                    source_field = select_fields[i]
                    source_alias = source_field['alias']
                    
                    # 查找源字段节点 - 改进匹配逻辑
                    source_field_id = None
                    
                    # 首先尝试通过字段别名精确匹配
                    for node in lineage['nodes']:
                        if node['type'] == 'select_source_field':
                            # 检查节点标签是否与源字段别名匹配
                            if node.get('label', '').endswith(f'.{source_alias}') or node.get('label') == source_alias:
                                source_field_id = node['id']
                                break
                    
                    # 如果没找到，尝试通过字段名匹配
                    if not source_field_id:
                        for orig_field in source_field['original']:
                            orig_field_name = orig_field['name']
                            orig_field_table = orig_field['table']
                            
                            # 处理表别名
                            actual_table_name = None
                            if orig_field_table:
                                if orig_field_table in table_alias_map:
                                    actual_table_name = table_alias_map[orig_field_table]
                                else:
                                    actual_table_name = orig_field_table
                            
                            # 查找匹配的源字段节点
                            search_label = f"{actual_table_name}.{orig_field_name}" if actual_table_name else orig_field_name
                            for node in lineage['nodes']:
                                if node['type'] == 'select_source_field' and node.get('label') == search_label:
                                    source_field_id = node['id']
                                    break
                            
                            if source_field_id:
                                break
                    
                    if source_field_id:
                        # 避免重复添加边
                        edge_exists = any(
                            edge['from'] == source_field_id and edge['to'] == target_field_id
                            for edge in lineage['edges']
                        )
                        if not edge_exists:
                            lineage['edges'].append({
                                'from': source_field_id,
                                'to': target_field_id,
                                'type': 'field_lineage'
                            })
        
        # 目标字段到目标表的关系
        if target_table and target_fields:
            for field_name in target_fields:
                target_field_id = f'target_field_{field_name}'
                target_table_id = f'target_table_{target_table}'
                # 避免重复添加边
                edge_exists = any(
                    edge['from'] == target_field_id and edge['to'] == target_table_id
                    for edge in lineage['edges']
                )
                if not edge_exists:
                    lineage['edges'].append({
                        'from': target_field_id,
                        'to': target_table_id,
                        'type': 'target_field_target'
                    })
        return lineage



@app.route('/')
def index():
    return render_template('index.html')

@app.route('/parse', methods=['POST'])
def parse_sql():
    data = request.json
    sql = data.get('sql', '')
    
    if not sql:
        return jsonify({'error': 'SQL语句不能为空'}), 400
    
    try:
        parser = SQLLineageParser()
        result = parser.parse_sql(sql)
        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/export', methods=['POST'])
def export_excel():
    data = request.json
    lineage = data.get('lineage', {})
    
    try:
        # 创建DataFrame
        nodes_data = []
        for node in lineage.get('nodes', []):
            node_data = {
                'ID': node.get('id', ''),
                '标签': node.get('label', ''),
                '类型': node.get('type', '')
            }
            if 'expression' in node:
                node_data['表达式'] = node.get('expression', '')
            if 'join_type' in node:
                node_data['JOIN类型'] = node.get('join_type', '')
            nodes_data.append(node_data)
        
        edges_data = []
        for edge in lineage.get('edges', []):
            edge_data = {
                '来源': edge.get('from', ''),
                '目标': edge.get('to', ''),
                '关系类型': edge.get('type', '')
            }
            if 'field' in edge:
                edge_data['字段'] = edge.get('field', '')
            edges_data.append(edge_data)
        
        nodes_df = pd.DataFrame(nodes_data)
        edges_df = pd.DataFrame(edges_data)
        
        # 创建Excel文件
        output = BytesIO()
        with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
            nodes_df.to_excel(writer, sheet_name='节点信息', index=False)
            edges_df.to_excel(writer, sheet_name='关系信息', index=False)
        
        output.seek(0)
        
        return send_file(
            output,
            as_attachment=True,
            download_name='sql_lineage_analysis.xlsx',
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
    except Exception as e:
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True)