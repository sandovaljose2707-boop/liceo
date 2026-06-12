from flask import Flask, render_template, request, redirect, url_for, session, jsonify, send_from_directory
from waitress import serve
import sqlite3
import hashlib
from datetime import datetime, timedelta
import os
import csv
import io
import pandas as pd
import time
from functools import wraps
import shutil
import threading

app = Flask(__name__, static_folder='static', static_url_path='/static')

# Activar colores ANSI en Windows
import sys
import ctypes
if sys.platform == 'win32':
    kernel32 = ctypes.windll.kernel32
    kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)

# ==================== CONFIGURACIÓN INICIAL ====================
# Diccionario para controlar intentos de login (IP: [intentos, primer_intento])
login_attempts = {}

# Crear carpeta de respaldos si no existe
if not os.path.exists('backups'):
    os.makedirs('backups')

# Secret key
app.secret_key = os.environ.get('SECRET_KEY', 'prisco_villasmil_2026_key_segura_x9k2')

# ==================== CONTROL DE IPs Y ACCESOS ====================

# Archivo para IPs bloqueadas
BLOQUEADAS_FILE = 'ips_bloqueadas.txt'

def cargar_ips_bloqueadas():
    try:
        with open(BLOQUEADAS_FILE, 'r') as f:
            return set([linea.strip() for linea in f.readlines()])
    except:
        return set()

def guardar_ip_bloqueada(ip):
    with open(BLOQUEADAS_FILE, 'a') as f:
        f.write(f"{ip}\n")

        # ==================== CONTROL DE INTENTOS DE LOGIN ====================
def rate_limit(max_attempts=50, window=60):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            ip = request.remote_addr
            now = time.time()
            
            # Limpiar intentos viejos
            if len(login_attempts) > 100:
                for ip_key in list(login_attempts.keys()):
                    if now - login_attempts[ip_key][1] > 3600:
                        del login_attempts[ip_key]
            
            if ip in login_attempts:
                attempts, first_attempt = login_attempts[ip]
                if now - first_attempt < window and attempts >= max_attempts:
                    return jsonify({'error': 'Demasiados intentos. Espere 1 minutos'}), 429
                if now - first_attempt >= window:
                    login_attempts[ip] = [1, now]
                else:
                    login_attempts[ip] = [attempts + 1, first_attempt]
            else:
                login_attempts[ip] = [1, now]
            return f(*args, **kwargs)
        return decorated
    return decorator

# Registrar todos los accesos automáticamente
@app.before_request
def registrar_todo_acceso():
    # No registrar archivos estáticos
    if request.path.startswith('/static'):
        return
    
    ip = request.remote_addr
    usuario = session.get('username', 'No autenticado')
    rol = session.get('rol', 'sin_rol')
    pagina = request.path
    hora = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    
    # Guardar en archivo
    try:
        with open('registro_accesos.txt', 'a', encoding='utf-8') as log:
            log.write(f"[{hora}] IP: {ip} | Usuario: {usuario} | Rol: {rol} | Pagina: {pagina}\n")
    except:
        pass
    
    # Mostrar en consola con colores por usuario
    COLORES_PROFESORES = [
        '\033[96m',   # Cyan
        '\033[92m',   # Verde
        '\033[95m',   # Morado
        '\033[93m',   # Amarillo
        '\033[94m',   # Azul
        '\033[97m',   # Blanco
        '\033[35m',   # Magenta
        '\033[36m',   # Turquesa
    ]
    reset = '\033[0m'
    if rol == 'admin':
        color = '\033[93m\033[1m'  # Amarillo negrita para admin
    elif rol == 'sin_rol':
        color = '\033[91m'         # Rojo para no autenticado
    else:
        # Color único por profesor basado en su username
        indice = abs(hash(usuario)) % len(COLORES_PROFESORES)
        color = COLORES_PROFESORES[indice]
    print(f"{color}📍 [{hora}] {ip} - {usuario} ({rol}) - {pagina}{reset}")

# Verificar IPs bloqueadas
@app.before_request
def verificar_ip_bloqueada():
    ip = request.remote_addr
    if ip in cargar_ips_bloqueadas():
        if not request.path.startswith('/static') and not request.path == '/login' and not request.path == '/verificar_sesion':
            return jsonify({'error': 'IP Bloqueada - Contacte al administrador'}), 403

# ==================== FUNCIONES DE BASE DE DATOS ====================

def get_db():
    conn = sqlite3.connect('liceo_asistencia.db', timeout=20)  # Espera 20 segundos si está ocupado
    conn.row_factory = sqlite3.Row
    # Activar modo WAL para mejor concurrencia
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
    return conn

def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()

def init_db():
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS usuarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        rol TEXT NOT NULL,
        nombre_completo TEXT NOT NULL
    )''')
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS estudiantes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cedula TEXT UNIQUE NOT NULL,
        nombre TEXT NOT NULL,
        apellido TEXT NOT NULL,
        grado TEXT NOT NULL,
        seccion TEXT NOT NULL,
        representante TEXT,
        telefono TEXT,
        activo BOOLEAN DEFAULT 1
    )''')
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS asistencia (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        estudiante_id INTEGER,
        fecha TEXT NOT NULL,
        estado TEXT NOT NULL,
        observacion TEXT,
        profesor_id INTEGER,
        profesor_nombre TEXT,
        materia TEXT,
     hora_registro TEXT,
       FOREIGN KEY (estudiante_id) REFERENCES estudiantes(id)
    )''')   
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS horarios_profesores (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profesor_id INTEGER NOT NULL,
        profesor_nombre TEXT NOT NULL,
        profesor_username TEXT NOT NULL,
        materia TEXT NOT NULL,
        grado TEXT NOT NULL,
        seccion TEXT NOT NULL,
        dia TEXT NOT NULL,
        hora TEXT NOT NULL,
        fecha_asignacion TEXT NOT NULL,
        FOREIGN KEY (profesor_id) REFERENCES usuarios (id)
    )''')
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS semana_semanero (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        estudiante_id INTEGER NOT NULL,
        semana_numero INTEGER NOT NULL,
        grado TEXT NOT NULL,
        seccion TEXT NOT NULL,
        fecha_asignacion TEXT NOT NULL,
        FOREIGN KEY (estudiante_id) REFERENCES estudiantes (id)
    )''')
    
    cursor.execute("SELECT * FROM usuarios WHERE username = 'admin'")
    if not cursor.fetchone():
        cursor.execute('''INSERT INTO usuarios (username, password, rol, nombre_completo) 
                         VALUES (?, ?, ?, ?)''', ('admin', hash_password('admin123'), 'admin', 'Administrador'))
    
    conn.commit()
    conn.close()

# ==================== RUTAS PRINCIPALES ====================

@app.route('/')
def index():
    if 'user_id' not in session:
        return render_template('index.html', pagina='login')
    return render_template('index.html', pagina='dashboard', usuario=session['nombre'], rol=session['rol'])

@app.route('/login', methods=['POST'])
@rate_limit(max_attempts=5, window=900)
def login():
    username = request.form['username']
    password = request.form['password']

    conn = get_db()
    user = conn.execute(
        "SELECT id, username, password, rol, nombre_completo FROM usuarios WHERE username = ?",
        (username,)
    ).fetchone()
    conn.close()
    
    if user and user['password'] == hash_password(password):
        session['user_id'] = user['id']
        session['username'] = user['username']
        session['rol'] = user['rol']
        session['nombre'] = user['nombre_completo']
        return jsonify({'success': True})
    
    return jsonify({'success': False, 'error': 'Usuario/contraseña incorrectos'})

@app.route('/logout')
def logout():
    session.clear()
    return jsonify({'success': True})

@app.route('/verificar_sesion')
def verificar_sesion():
    if 'user_id' in session:
        return jsonify({
            'logueado': True,
            'rol': session['rol'],
            'nombre': session['nombre'],
            'user_id': session['user_id'],
            'username': session['username']
        })
    return jsonify({'logueado': False})

# ==================== GESTIÓN DE ESTUDIANTES ====================

@app.route('/api/estudiantes')
def api_estudiantes():
    if 'user_id' not in session:
        return jsonify({'error': 'No autorizado'}), 401
    
    grado = request.args.get('grado', '')
    seccion = request.args.get('seccion', '')
    
    conn = get_db()
    if grado and seccion:
        estudiantes_list = conn.execute('''SELECT id, cedula, nombre, apellido, grado, seccion, representante, telefono, activo 
                                         FROM estudiantes WHERE activo = 1 AND grado = ? AND seccion = ? 
                                         ORDER BY apellido''', (grado, seccion)).fetchall()
    else:
        estudiantes_list = conn.execute(
            'SELECT id, cedula, nombre, apellido, grado, seccion, representante, telefono, activo FROM estudiantes WHERE activo = 1 ORDER BY grado, seccion, apellido'
        ).fetchall()
    conn.close()
    
    return jsonify([dict(est) for est in estudiantes_list])

@app.route('/api/estudiantes/agregar', methods=['POST'])
def api_agregar_estudiante():
    if 'user_id' not in session or session['rol'] != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    data = request.json
    conn = get_db()
    cursor = conn.cursor()
    
    try:
        cursor.execute('''INSERT INTO estudiantes (cedula, nombre, apellido, grado, seccion, representante, telefono) 
                       VALUES (?, ?, ?, ?, ?, ?, ?)''', 
                    (data['cedula'], data['nombre'], data['apellido'], data['grado'], data['seccion'], 
                     data.get('representante', ''), data.get('telefono', '')))
        conn.commit()
        return jsonify({'success': True, 'message': 'Estudiante agregado', 'id': cursor.lastrowid})
    except sqlite3.IntegrityError:
        return jsonify({'error': 'Ya existe un estudiante con esa cédula'}), 400
    finally:
        conn.close()

@app.route('/api/estudiantes/eliminar/<int:id>', methods=['DELETE'])
def api_eliminar_estudiante(id):
    if 'user_id' not in session or session['rol'] != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    conn = get_db()
    conn.execute('UPDATE estudiantes SET activo = 0 WHERE id = ?', (id,))
    conn.commit()
    conn.close()
    
    return jsonify({'success': True})

# ==================== CARGA MASIVA ====================

@app.route('/api/estudiantes/masivo', methods=['POST'])
def api_estudiantes_masivo():
    if 'user_id' not in session or session['rol'] != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    data = request.json
    estudiantes = data.get('estudiantes', [])
    
    conn = get_db()
    cursor = conn.cursor()
    cargados = 0
    errores = []
    
    for est in estudiantes:
        cedula = est.get('cedula', '').strip()
        nombre = est.get('nombre', '').strip()
        apellido = est.get('apellido', '').strip()
        representante = est.get('representante', '').strip()
        telefono = est.get('telefono', '').strip()
        grado = est.get('grado', '')
        seccion = est.get('seccion', '')
        
        if not cedula or not nombre or not apellido:
            errores.append(f'Faltan datos para {cedula or "desconocido"}')
            continue
        
        cedula = ''.join(filter(str.isdigit, cedula))
        telefono = ''.join(filter(str.isdigit, telefono))
        
        if not cedula:
            errores.append(f'Cédula inválida para {nombre} {apellido}')
            continue
        
        try:
            cursor.execute('''INSERT INTO estudiantes (cedula, nombre, apellido, grado, seccion, representante, telefono, activo) 
                           VALUES (?, ?, ?, ?, ?, ?, ?, 1)''', 
                        (cedula, nombre, apellido, grado, seccion, representante, telefono))
            conn.commit()
            cargados += 1
        except sqlite3.IntegrityError:
            errores.append(f'Ya existe estudiante con cédula {cedula}')
        except Exception as e:
            errores.append(f'Error con cédula {cedula}: {str(e)}')
    
    conn.close()
    return jsonify({'success': True, 'cargados': cargados, 'errores': errores})

# ==================== VACIAR TODO ====================

@app.route('/api/estudiantes/vaciar_todo', methods=['DELETE'])
def api_vaciar_todo():
    if 'user_id' not in session or session['rol'] != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    conn = get_db()
    try:
        conn.execute('DELETE FROM asistencia')
        conn.execute('DELETE FROM semana_semanero')
        conn.execute('DELETE FROM estudiantes')
        conn.execute("DELETE FROM sqlite_sequence WHERE name='estudiantes'")
        conn.execute("DELETE FROM sqlite_sequence WHERE name='asistencia'")
        conn.execute("DELETE FROM sqlite_sequence WHERE name='semana_semanero'")
        conn.commit()
        return jsonify({'success': True, 'message': 'Todos los estudiantes, asistencias y semaneros eliminados'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

# ==================== CARGA DE ARCHIVOS ====================

@app.route('/api/estudiantes/carga_archivo', methods=['POST'])
def api_carga_archivo():
    if 'user_id' not in session or session['rol'] != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    if 'archivo' not in request.files:
        return jsonify({'error': 'No se envió ningún archivo'}), 400
    
    archivo = request.files['archivo']
    if archivo.filename == '':
        return jsonify({'error': 'No se seleccionó ningún archivo'}), 400
    
    grado = request.form.get('grado', '')
    seccion = request.form.get('seccion', '')
    
    if not grado or not seccion:
        return jsonify({'error': 'Debe seleccionar grado y sección'}), 400
    
    try:
        cargados = 0
        errores = []
        filas_procesadas = 0
        
        conn = get_db()
        cursor = conn.cursor()
        filename = archivo.filename.lower()
        
        if filename.endswith(('.xlsx', '.xls')):
            df = pd.read_excel(archivo, header=None, dtype=str, skiprows=4)
            df = df.fillna('')
            
            for idx, row in df.iterrows():
                filas_procesadas += 1
                if all(pd.isna(row[i]) or str(row[i]).strip() == '' for i in range(1, min(6, len(row)))):
                    continue
                
                cedula = str(row[1]).strip() if len(row) > 1 and pd.notna(row[1]) else ''
                nombre = str(row[2]).strip() if len(row) > 2 and pd.notna(row[2]) else ''
                apellido = str(row[3]).strip() if len(row) > 3 and pd.notna(row[3]) else ''
                representante = str(row[4]).strip() if len(row) > 4 and pd.notna(row[4]) else ''
                telefono = str(row[5]).strip() if len(row) > 5 and pd.notna(row[5]) else ''
                
                telefono = ''.join(filter(str.isdigit, telefono))
                cedula = ''.join(filter(str.isdigit, cedula))
                
                if not cedula or not nombre or not apellido:
                    errores.append(f'Fila {idx+1}: Faltan datos obligatorios')
                    continue
                
                try:
                    cursor.execute('''INSERT INTO estudiantes (cedula, nombre, apellido, grado, seccion, representante, telefono) 
                                   VALUES (?, ?, ?, ?, ?, ?, ?)''', 
                                (cedula, nombre, apellido, grado, seccion, representante, telefono))
                    conn.commit()
                    cargados += 1
                except sqlite3.IntegrityError:
                    errores.append(f'Fila {idx+1}: Ya existe estudiante con cédula {cedula}')
                except Exception as e:
                    errores.append(f'Fila {idx+1}: Error {str(e)}')
        
        elif filename.endswith(('.csv', '.txt')):
            contenido = archivo.read().decode('utf-8')
            lector = csv.reader(io.StringIO(contenido))
            es_primera_fila = True
            
            for row_idx, row in enumerate(lector, start=1):
                if es_primera_fila:
                    es_primera_fila = False
                    if row and len(row) >= 1 and not row[0].isdigit():
                        continue
                
                if not row or not any(row):
                    continue
                
                filas_procesadas += 1
                while len(row) < 5:
                    row.append('')
                
                cedula = str(row[0]).strip() if row[0] else ''
                nombre = str(row[1]).strip() if row[1] else ''
                apellido = str(row[2]).strip() if row[2] else ''
                representante = str(row[3]).strip() if row[3] else ''
                telefono = str(row[4]).strip() if row[4] else ''
                
                telefono = ''.join(filter(str.isdigit, telefono))
                cedula = ''.join(filter(str.isdigit, cedula))
                
                if not cedula or not nombre or not apellido:
                    errores.append(f'Fila {row_idx}: Faltan datos obligatorios')
                    continue
                
                try:
                    cursor.execute('''INSERT INTO estudiantes (cedula, nombre, apellido, grado, seccion, representante, telefono) 
                                   VALUES (?, ?, ?, ?, ?, ?, ?)''', 
                                (cedula, nombre, apellido, grado, seccion, representante, telefono))
                    conn.commit()
                    cargados += 1
                except sqlite3.IntegrityError:
                    errores.append(f'Fila {row_idx}: Ya existe estudiante con cédula {cedula}')
                except Exception as e:
                    errores.append(f'Fila {row_idx}: Error {str(e)}')
        else:
            conn.close()
            return jsonify({'error': 'Formato no soportado. Use Excel (.xlsx, .xls) o CSV (.csv)'}), 400
        
        conn.close()
        return jsonify({'success': True, 'cargados': cargados, 'errores': errores[:15], 'total_filas': filas_procesadas})
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': f'Error al procesar el archivo: {str(e)}'}), 500

# ==================== ASISTENCIA ====================

@app.route('/api/asistencia/guardar', methods=['POST'])
def api_guardar_asistencia():
    if 'user_id' not in session:
        return jsonify({'error': 'No autorizado'}), 401
    
    data = request.json
    fecha = data.get('fecha', datetime.now().strftime('%Y-%m-%d'))
    asistencias = data.get('asistencias', [])
    
    conn = get_db()
    for asist in asistencias:
        materia = asist.get('materia', '')
        existe = conn.execute('SELECT id FROM asistencia WHERE estudiante_id = ? AND fecha = ? AND materia = ?',
                             (asist['id'], fecha, materia)).fetchone()
        if existe:
            conn.execute('UPDATE asistencia SET estado = ?, observacion = ? WHERE estudiante_id = ? AND fecha = ? AND materia = ?',
                        (asist['estado'], asist.get('observacion', ''), asist['id'], fecha, materia))
        else:
            conn.execute('''INSERT INTO asistencia (estudiante_id, fecha, estado, observacion, profesor_id, profesor_nombre, materia, hora_registro) 
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)''', 
                        (asist['id'], fecha, asist['estado'], asist.get('observacion', ''),
                         session.get('user_id'), session.get('nombre'), asist.get('materia', ''), 
                         datetime.now().strftime('%H:%M')))
    
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/asistencia/consultar')
def api_consultar_asistencia():
    if 'user_id' not in session:
        return jsonify({'error': 'No autorizado'}), 401
    
    fecha = request.args.get('fecha', datetime.now().strftime('%Y-%m-%d'))
    grado = request.args.get('grado', '')
    seccion = request.args.get('seccion', '')
    
    conn = get_db()
    query = '''SELECT e.id, e.nombre, e.apellido, e.grado, e.seccion, e.cedula, e.representante, e.telefono,
                      a.estado, a.observacion, a.profesor_nombre, a.materia, a.hora_registro 
               FROM estudiantes e 
               LEFT JOIN asistencia a ON e.id = a.estudiante_id AND a.fecha = ?
               WHERE e.activo = 1'''
    params = [fecha]
    
    if grado:
        query += " AND e.grado = ?"
        params.append(grado)
    if seccion:
        query += " AND e.seccion = ?"
        params.append(seccion)
    
    query += " ORDER BY e.grado, e.seccion, e.apellido"
    asistencias = conn.execute(query, params).fetchall()
    conn.close()
    return jsonify([dict(a) for a in asistencias])

@app.route('/api/estadisticas')
def api_estadisticas():
    if 'user_id' not in session:
        return jsonify({'error': 'No autorizado'}), 401
    
    fecha = request.args.get('fecha', datetime.now().strftime('%Y-%m-%d'))
    grado = request.args.get('grado', '')
    seccion = request.args.get('seccion', '')
    
    conn = get_db()
    query = '''SELECT COUNT(*) as total,
                      SUM(CASE WHEN a.estado = 'Presente' THEN 1 ELSE 0 END) as presentes,
                      SUM(CASE WHEN a.estado = 'Ausente' THEN 1 ELSE 0 END) as ausentes,
                      SUM(CASE WHEN a.estado = 'Retardo' THEN 1 ELSE 0 END) as retardos,
                      SUM(CASE WHEN a.estado = 'Pase de Emergencia' THEN 1 ELSE 0 END) as pases,
                      SUM(CASE WHEN a.estado = 'Jubilado' THEN 1 ELSE 0 END) as jubilados
               FROM estudiantes e
               LEFT JOIN asistencia a ON e.id = a.estudiante_id AND a.fecha = ?
               WHERE e.activo = 1'''
    params = [fecha]
    
    if grado:
        query += " AND e.grado = ?"
        params.append(grado)
    if seccion:
        query += " AND e.seccion = ?"
        params.append(seccion)
    
    stats = conn.execute(query, params).fetchone()
    conn.close()
    return jsonify(dict(stats))

# ==================== SEMANERO ====================

@app.route('/api/semanero/todas', methods=['GET'])
def api_semanero_todas():
    if 'user_id' not in session:
        return jsonify({'error': 'No autorizado'}), 401
    
    grado = request.args.get('grado', '')
    seccion = request.args.get('seccion', '')
    
    conn = get_db()
    if grado and seccion:
        semanas = conn.execute('''
            SELECT s.*, e.nombre, e.apellido, e.cedula
            FROM semana_semanero s
            JOIN estudiantes e ON s.estudiante_id = e.id
            WHERE s.grado = ? AND s.seccion = ?
            ORDER BY s.semana_numero, e.apellido
        ''', (grado, seccion)).fetchall()
    else:
        semanas = conn.execute('''
            SELECT s.*, e.nombre, e.apellido, e.cedula
            FROM semana_semanero s
            JOIN estudiantes e ON s.estudiante_id = e.id
            ORDER BY s.grado, s.seccion, s.semana_numero, e.apellido
        ''').fetchall()
    conn.close()
    return jsonify([dict(s) for s in semanas])

@app.route('/api/semanero/asignar', methods=['POST'])
def api_semanero_asignar():
    if 'user_id' not in session or session['rol'] not in ('admin', 'profesor'):
        return jsonify({'error': 'No autorizado'}), 401
    
    data = request.json
    estudiante_id = data.get('estudiante_id')
    semana_numero = data.get('semana_numero')
    grado = data.get('grado')
    seccion = data.get('seccion')
    
    if not estudiante_id or not semana_numero or not grado or not seccion:
        return jsonify({'error': 'Faltan datos'}), 400
    
    conn = get_db()
    existe = conn.execute('''
        SELECT id FROM semana_semanero 
        WHERE estudiante_id = ? AND semana_numero = ? AND grado = ? AND seccion = ?
    ''', (estudiante_id, semana_numero, grado, seccion)).fetchone()
    
    if not existe:
        conn.execute('''
            INSERT INTO semana_semanero (estudiante_id, semana_numero, grado, seccion, fecha_asignacion)
            VALUES (?, ?, ?, ?, ?)
        ''', (estudiante_id, semana_numero, grado, seccion, datetime.now().isoformat()))
        conn.commit()
        conn.close()
        return jsonify({'success': True, 'action': 'asignado'})
    else:
        conn.execute('''
            DELETE FROM semana_semanero 
            WHERE estudiante_id = ? AND semana_numero = ? AND grado = ? AND seccion = ?
        ''', (estudiante_id, semana_numero, grado, seccion))
        conn.commit()
        conn.close()
        return jsonify({'success': True, 'action': 'removido'})

# ==================== USUARIOS ====================

@app.route('/api/usuarios')
def api_usuarios():
    if 'user_id' not in session or session['rol'] != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    conn = get_db()
    usuarios_list = conn.execute('SELECT id, username, rol, nombre_completo FROM usuarios ORDER BY id').fetchall()
    conn.close()
    return jsonify([dict(u) for u in usuarios_list])

@app.route('/api/usuarios/agregar', methods=['POST'])
def api_agregar_usuario():
    if 'user_id' not in session or session['rol'] != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    data = request.json
    conn = get_db()
    cursor = conn.cursor()
    
    try:
        cursor.execute('''INSERT INTO usuarios (username, password, rol, nombre_completo) 
                       VALUES (?, ?, ?, ?)''', 
                    (data['username'], hash_password(data['password']), data['rol'], data['nombre_completo']))
        conn.commit()
        return jsonify({'success': True, 'id': cursor.lastrowid})
    except sqlite3.IntegrityError:
        return jsonify({'error': 'El usuario ya existe'}), 400
    finally:
        conn.close()

@app.route('/api/usuarios/eliminar/<int:id>', methods=['DELETE'])
def api_eliminar_usuario(id):
    if 'user_id' not in session or session['rol'] != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    if id == 1:
        return jsonify({'error': 'No se puede eliminar al administrador principal'}), 400
    
    conn = get_db()
    conn.execute('DELETE FROM usuarios WHERE id = ?', (id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

# ==================== CONTROL DE IPs - RUTAS DE ADMIN ====================

@app.route('/api/ver_ips')
def ver_ips():
    if 'user_id' not in session or session.get('rol') != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    try:
        with open('registro_accesos.txt', 'r', encoding='utf-8') as log:
            lineas = log.readlines()
    except FileNotFoundError:
        lineas = ["No hay registros aún"]
    
    registros = []
    for linea in lineas[-200:]:
        if '|' in linea:
            linea_limpia = linea.replace('[', '').replace(']', '').strip()
            partes = linea_limpia.split(' | ')
            if len(partes) >= 4:
                registros.append({
                    'fecha': partes[0],
                    'ip': partes[1].replace('IP: ', ''),
                    'usuario': partes[2].replace('Usuario: ', ''),
                    'rol': partes[3].replace('Rol: ', ''),
                    'pagina': partes[4].replace('Pagina: ', '') if len(partes) > 4 else ''
                })
    
    return jsonify({
        'total_registros': len(lineas),
        'ultimos_50': registros[-50:],
        'ips_unicas': list(set([r['ip'] for r in registros]))
    })

@app.route('/api/bloquear_ip', methods=['POST'])
def bloquear_ip():
    if 'user_id' not in session or session.get('rol') != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    data = request.json
    ip = data.get('ip')
    
    # Evitar que el admin se bloquee a sí mismo
    if ip == request.remote_addr:
        return jsonify({'error': 'No puedes bloquear tu propia IP'}), 400
    
    if ip:
        guardar_ip_bloqueada(ip)
        return jsonify({'success': True, 'message': f'IP {ip} bloqueada'})
    return jsonify({'error': 'IP no válida'}), 400

@app.route('/api/ips_bloqueadas', methods=['GET'])
def obtener_ips_bloqueadas():
    if 'user_id' not in session or session.get('rol') != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    return jsonify({'ips': list(cargar_ips_bloqueadas())})

# ==================== HORARIOS DE PROFESORES ====================

@app.route('/api/horarios', methods=['GET'])
def api_get_horarios():
    if 'user_id' not in session:
        return jsonify({'error': 'No autorizado'}), 401
    
    conn = get_db()
    horarios = conn.execute('SELECT * FROM horarios_profesores ORDER BY profesor_id, dia, hora').fetchall()
    conn.close()
    return jsonify([dict(h) for h in horarios])

@app.route('/api/horarios', methods=['POST'])
def api_add_horario():
    if 'user_id' not in session or session['rol'] != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    data = request.json
    conn = get_db()
    cursor = conn.cursor()
    
    try:
        cursor.execute('''INSERT INTO horarios_profesores 
                       (profesor_id, profesor_nombre, profesor_username, materia, grado, seccion, dia, hora, fecha_asignacion)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    (data['profesor_id'], data['profesor_nombre'], data['profesor_username'],
                     data['materia'], data['grado'], data['seccion'], data['dia'], data['hora'],
                     datetime.now().isoformat()))
        conn.commit()
        return jsonify({'success': True, 'id': cursor.lastrowid})
    except Exception as e:
        return jsonify({'error': str(e)}), 400
    finally:
        conn.close()

@app.route('/api/horarios/<int:id>', methods=['DELETE'])
def api_delete_horario(id):
    if 'user_id' not in session or session['rol'] != 'admin':
        return jsonify({'error': 'No autorizado'}), 401
    
    conn = get_db()
    conn.execute('DELETE FROM horarios_profesores WHERE id = ?', (id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

# ==================== RESPALDOS AUTOMÁTICOS ====================

def hacer_respaldo():
    """Copia la base de datos a la carpeta backups"""
    try:
        fecha = datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
        origen = 'liceo_asistencia.db'
        destino = f'backups/respaldo_{fecha}.db'
        
        if os.path.exists(origen):
            shutil.copy(origen, destino)
            # Borrar respaldos más viejos de 30 días
            for archivo in os.listdir('backups'):
                ruta = os.path.join('backups', archivo)
                if os.path.isfile(ruta):
                    try:
                        fecha_archivo = archivo.replace('respaldo_', '').replace('.db', '')
                        fecha_archivo_dt = datetime.strptime(fecha_archivo, '%Y-%m-%d_%H-%M-%S')
                        if (datetime.now() - fecha_archivo_dt).days > 30:
                            os.remove(ruta)
                    except:
                        pass
            print(f"✅ Respaldo creado: {destino}")
        else:
            print("⚠️ No se encontró la base de datos para respaldar")
    except Exception as e:
        print(f"❌ Error al hacer respaldo: {e}")

def iniciar_respaldos_automaticos():
    """Ejecuta respaldos cada 24 horas en un hilo separado"""
    def respaldo_loop():
        while True:
            ahora = datetime.now()
            proxima_ejecucion = ahora.replace(hour=17, minute=0, second=0, microsecond=0)
            if ahora >= proxima_ejecucion:
                proxima_ejecucion = proxima_ejecucion + timedelta(days=1)
            
            tiempo_espera = (proxima_ejecucion - ahora).total_seconds()
            time.sleep(tiempo_espera)
            hacer_respaldo()
    
    hilo = threading.Thread(target=respaldo_loop, daemon=True)
    hilo.start()
    print("🔄 Sistema de respaldos automáticos activado (5:00 PM)")


# ==================== INICIAR SERVIDOR ====================

if __name__ == '__main__':
    init_db()
    
    # Iniciar respaldos automáticos
    iniciar_respaldos_automaticos()
    
    print("="*60)
    print("SISTEMA DE ASISTENCIA WEB INICIADO")
    print("="*60)
    print("📚 USUARIOS DISPONIBLES:")
    print("-"*40)
    print("👑 ADMINISTRADORES:")
    print("   Usuario: admin     | Contraseña: admin123")
    print("-"*40)
    print("👨‍🏫 PROFESORES:")
    print("   Usuario: profesor  | Contraseña: profesor123")
    print("="*60)
    print("🌐 Abre tu navegador y ve a: http://127.0.0.1:5000")
    print("="*60)
    print("🔒 CONTROL DE IPs ACTIVADO")
    print("   - Las IPs se registran automáticamente")
    print("   - Admin puede ver IPs en /api/ver_ips")
    print("="*60)
    print("💾 RESPALDOS AUTOMÁTICOS ACTIVADOS (5:00 PM)")
    print("   - Los respaldos se guardan en carpeta 'backups/'")
    print("="*60)
    
    serve(app, host='127.0.0.1', port=5000, threads=6)