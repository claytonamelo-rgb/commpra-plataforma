-- Schema da base Commpra (DuckDB). Datas de semana: domingo (inicio) a sábado (fim), como a ANP publica.

CREATE TABLE IF NOT EXISTS local (
    local_id   VARCHAR PRIMARY KEY,   -- 'BR' | 'REG_' + sigla da região IBGE (REG_N, REG_NE, REG_CO, REG_SE, REG_S) | sigla da UF | código IBGE do município (7 dígitos)
    nivel      VARCHAR NOT NULL,      -- 'brasil' | 'regiao' | 'uf' | 'municipio'
    nome       VARCHAR NOT NULL,
    uf         VARCHAR,               -- sigla da UF (municípios e UFs)
    regiao     VARCHAR,               -- sigla da região
    cod_ibge   INTEGER
);

CREATE TABLE IF NOT EXISTS produto (
    produto_id VARCHAR PRIMARY KEY,   -- ex.: 'diesel_s10'
    nome       VARCHAR NOT NULL,
    unidade    VARCHAR NOT NULL
);

-- Nome do produto como aparece em cada fonte da ANP -> produto padronizado
CREATE TABLE IF NOT EXISTS produto_alias (
    fonte      VARCHAR NOT NULL,      -- 'revenda' | 'distribuicao'
    nome_anp   VARCHAR NOT NULL,
    produto_id VARCHAR NOT NULL,
    PRIMARY KEY (fonte, nome_anp)
);

CREATE TABLE IF NOT EXISTS preco_revenda_semanal (
    semana_inicio DATE NOT NULL,
    semana_fim    DATE NOT NULL,
    local_id      VARCHAR NOT NULL,
    produto_id    VARCHAR NOT NULL,
    postos        INTEGER,
    preco_medio   DOUBLE,
    desvio_padrao DOUBLE,
    preco_min     DOUBLE,
    preco_max     DOUBLE,
    coef_var      DOUBLE,
    origem        VARCHAR NOT NULL,   -- 'ANP' | 'repetido' (último preço publicado repetido numa semana sem dado)
    semana_ref    DATE,               -- quando origem='repetido': semana de onde o preço foi copiado
    arquivo       VARCHAR,
    PRIMARY KEY (semana_inicio, local_id, produto_id)
);

CREATE TABLE IF NOT EXISTS preco_distribuicao_semanal (
    semana_inicio DATE NOT NULL,
    semana_fim    DATE NOT NULL,
    local_id      VARCHAR NOT NULL,
    produto_id    VARCHAR NOT NULL,
    preco_medio   DOUBLE,
    desvio_padrao DOUBLE,
    origem        VARCHAR NOT NULL,   -- 'ANP' | 'repetido'
    semana_ref    DATE,
    arquivo       VARCHAR,
    PRIMARY KEY (semana_inicio, local_id, produto_id)
);

-- Estimativa do preço de distribuição nas semanas que a ANP ainda não publicou
-- (commpra.estimativa.producao; metodologia em docs/metodologia/estimativa-distribuicao.md).
-- Nunca é apagada nem alterada: cada execução que muda algum valor grava uma VERSÃO nova (gerado_em).
-- Versões antigas ficam para consulta futura e para o placar de acertos.
CREATE TABLE IF NOT EXISTS estimativa_versao (
    versao          VARCHAR PRIMARY KEY,  -- 'produto@AAAA-MM-DDTHH:MM:SS'
    produto_id      VARCHAR NOT NULL,
    gerado_em       TIMESTAMP NOT NULL,
    corte           DATE NOT NULL,        -- última semana de revenda usada (semana_fim)
    ultima_oficial  DATE NOT NULL,        -- semana_fim do último preço de distribuição publicado
    versao_modelo   VARCHAR NOT NULL,
    linhas          INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS preco_distribuicao_estimado (
    versao          VARCHAR NOT NULL,     -- estimativa_versao.versao
    semana_inicio   DATE NOT NULL,
    semana_fim      DATE NOT NULL,
    local_id        VARCHAR NOT NULL,
    produto_id      VARCHAR NOT NULL,
    preco_estimado  DOUBLE NOT NULL,      -- mesma definição do preço publicado (etanol sem ICMS-ST)
    metodo          VARCHAR NOT NULL,
    semanas_sem_dado INTEGER NOT NULL,
    PRIMARY KEY (versao, semana_inicio, local_id, produto_id)
);

-- Probabilidade de a estimativa ficar a até ±5% do preço oficial, por produto e local, medida no backtest
-- (commpra.estimativa.acerto). Refeita quando a ANP publica distribuição nova.
CREATE TABLE IF NOT EXISTS estimativa_acerto (
    produto_id  VARCHAR NOT NULL,
    local_id    VARCHAR NOT NULL,
    nivel       VARCHAR NOT NULL,
    prob        DOUBLE NOT NULL,          -- do local (puxada para a do nível quando há poucas observações)
    prob_nivel  DOUBLE NOT NULL,          -- do produto e nível geográfico
    n           INTEGER NOT NULL,         -- estimativas do local comparadas com o oficial
    periodo     VARCHAR NOT NULL,         -- ex.: '2024-10..2026-11' (datas de corte)
    calculado_em TIMESTAMP NOT NULL,
    PRIMARY KEY (produto_id, local_id)
);

-- Histórico dos valores oficiais de distribuição como a ANP publicou (a ANP revisa dados preliminares).
-- Uma linha nova a cada valor novo ou revisado. carga_inicial = valor já existia quando o histórico
-- começou a ser gravado (29/11/2026); a data real da primeira publicação é desconhecida.
CREATE TABLE IF NOT EXISTS preco_distribuicao_publicacao (
    semana_inicio   DATE NOT NULL,
    local_id        VARCHAR NOT NULL,
    produto_id      VARCHAR NOT NULL,
    preco_medio     DOUBLE NOT NULL,
    visto_em        TIMESTAMP NOT NULL,
    carga_inicial   BOOLEAN NOT NULL,
    PRIMARY KEY (semana_inicio, local_id, produto_id, visto_em)
);

-- ICMS-ST do etanol hidratado por UF e vigência (CONFAZ). Ver docs/processos/icms-st-etanol.md
CREATE TABLE IF NOT EXISTS icms_st_etanol (
    uf                VARCHAR NOT NULL,
    vigencia_inicio   DATE NOT NULL,
    vigencia_fim      DATE,             -- NULL = vigente
    pmpf              DOUBLE,           -- R$/l, base de cálculo (Ato COTEPE/ICMS)
    aliquota          DOUBLE,           -- ex.: 0.18
    icms_st_por_litro DOUBLE,           -- valor a somar ao preço de distribuição publicado pela ANP
    metodo            VARCHAR,          -- como icms_st_por_litro foi calculado
    fonte_ato         VARCHAR,          -- ex.: 'Ato COTEPE/ICMS nº 12/2026'
    fonte_url         VARCHAR,
    observacao        VARCHAR,
    coletado_em       TIMESTAMP,
    PRIMARY KEY (uf, vigencia_inicio)
);

-- Períodos em que a ANP não publicou (ou publicou parcialmente) e o app deve mostrar um aviso
CREATE TABLE IF NOT EXISTS aviso_periodo (
    fonte   VARCHAR NOT NULL,   -- 'revenda' | 'distribuicao'
    inicio  DATE NOT NULL,
    fim     DATE NOT NULL,
    texto   VARCHAR NOT NULL
);

-- Controle de versões dos arquivos baixados
CREATE TABLE IF NOT EXISTS fonte_arquivo (
    fonte         VARCHAR NOT NULL,
    url           VARCHAR PRIMARY KEY,
    sha256        VARCHAR,
    tamanho       BIGINT,
    last_modified VARCHAR,
    baixado_em    TIMESTAMP,
    carregado_em  TIMESTAMP
);

CREATE TABLE IF NOT EXISTS carga_log (
    executado_em TIMESTAMP NOT NULL,
    fonte        VARCHAR,
    acao         VARCHAR,     -- 'verificado' | 'baixado' | 'carregado' | 'erro' | 'novo_arquivo'
    detalhe      VARCHAR
);

-- Margem bruta do posto = preço de revenda - preço de distribuição (mesma semana, local e produto).
-- Para o etanol, preco_distribuicao_ajustado soma o ICMS-ST vigente na UF (quando disponível).
CREATE OR REPLACE VIEW v_margem_posto_semanal AS
SELECT
    r.semana_inicio, r.semana_fim, r.local_id, l.nivel, l.nome AS local_nome, l.uf, r.produto_id,
    r.preco_medio                          AS preco_revenda,
    d.preco_medio                          AS preco_distribuicao,
    st.icms_st_por_litro                   AS icms_st_etanol,
    d.preco_medio + COALESCE(CASE WHEN r.produto_id = 'etanol' THEN st.icms_st_por_litro END, 0)
                                           AS preco_distribuicao_ajustado,
    r.preco_medio - (d.preco_medio + COALESCE(CASE WHEN r.produto_id = 'etanol' THEN st.icms_st_por_litro END, 0))
                                           AS margem_bruta_posto,
    (r.produto_id = 'etanol' AND st.icms_st_por_litro IS NULL AND l.nivel IN ('uf','municipio'))
                                           AS etanol_sem_ajuste_icms,
    r.origem                               AS origem_revenda,
    d.origem                               AS origem_distribuicao
FROM preco_revenda_semanal r
JOIN preco_distribuicao_semanal d USING (semana_inicio, local_id, produto_id)
JOIN local l USING (local_id)
LEFT JOIN icms_st_etanol st
       ON st.uf = l.uf
      AND r.semana_inicio >= st.vigencia_inicio
      AND (st.vigencia_fim IS NULL OR r.semana_inicio <= st.vigencia_fim);

-- Cobertura da ANP por município. Mantém todos os municípios já pesquisados: os que saíram da
-- pesquisa ficam como histórico (serão úteis para estimar preços de municípios sem cobertura
-- a partir de vizinhos). O app foca nos que têm cobertura atual (ativo = true).
CREATE OR REPLACE VIEW v_cobertura_municipio AS
WITH ult AS (SELECT max(semana_inicio) AS ultima_geral FROM preco_revenda_semanal)
SELECT
    l.local_id, l.nome, l.uf,
    min(r.semana_inicio)                                   AS primeira_semana,
    max(r.semana_inicio)                                   AS ultima_semana,
    count(DISTINCT r.semana_inicio) FILTER (WHERE r.origem = 'ANP') AS semanas_publicadas,
    max(r.semana_inicio) >= (SELECT ultima_geral FROM ult) - INTERVAL 8 WEEK AS ativo
FROM preco_revenda_semanal r
JOIN local l USING (local_id)
WHERE l.nivel = 'municipio'
GROUP BY ALL;

-- Versão vigente de cada produto (a mais recente)
CREATE OR REPLACE VIEW v_estimativa_vigente AS
SELECT e.*, v.gerado_em, v.corte, v.ultima_oficial, v.versao_modelo
FROM preco_distribuicao_estimado e
JOIN estimativa_versao v USING (versao, produto_id)
QUALIFY v.gerado_em = max(v.gerado_em) OVER (PARTITION BY e.produto_id);

-- Margem bruta para o app: dado oficial quando existe; senão, a estimativa vigente.
CREATE OR REPLACE VIEW v_margem_posto_semanal_com_estimativa AS
WITH dist AS (
    SELECT semana_inicio, local_id, produto_id, preco_medio AS preco, false AS estimado, origem,
           NULL::VARCHAR AS versao
    FROM preco_distribuicao_semanal
    UNION ALL
    SELECT e.semana_inicio, e.local_id, e.produto_id, e.preco_estimado, true, 'estimado', e.versao
    FROM v_estimativa_vigente e ANTI JOIN preco_distribuicao_semanal d USING (semana_inicio, local_id, produto_id)
)
SELECT
    r.semana_inicio, r.semana_fim, r.local_id, l.nivel, l.nome AS local_nome, l.uf, r.produto_id,
    r.preco_medio                                   AS preco_revenda,
    d.preco                                         AS preco_distribuicao,
    d.estimado                                      AS distribuicao_estimada,
    d.versao                                        AS versao_estimativa,
    CASE WHEN d.estimado THEN a.prob END            AS prob_dentro_5pct,
    st.icms_st_por_litro                            AS icms_st_etanol,
    d.preco + COALESCE(CASE WHEN r.produto_id = 'etanol' THEN st.icms_st_por_litro END, 0)
                                                    AS preco_distribuicao_ajustado,
    r.preco_medio - (d.preco + COALESCE(CASE WHEN r.produto_id = 'etanol' THEN st.icms_st_por_litro END, 0))
                                                    AS margem_bruta_posto,
    (r.produto_id = 'etanol' AND st.icms_st_por_litro IS NULL AND l.nivel IN ('uf','municipio'))
                                                    AS etanol_sem_ajuste_icms,
    r.origem                                        AS origem_revenda,
    d.origem                                        AS origem_distribuicao
FROM preco_revenda_semanal r
JOIN dist d USING (semana_inicio, local_id, produto_id)
JOIN local l USING (local_id)
LEFT JOIN estimativa_acerto a ON a.produto_id = r.produto_id AND a.local_id = r.local_id
LEFT JOIN icms_st_etanol st
       ON st.uf = l.uf
      AND r.semana_inicio >= st.vigencia_inicio
      AND (st.vigencia_fim IS NULL OR r.semana_inicio <= st.vigencia_fim);

-- Primeira e última publicação oficial de cada semana (para placar e contratos)
CREATE OR REPLACE VIEW v_distribuicao_publicacoes AS
SELECT semana_inicio, local_id, produto_id,
       arg_min(preco_medio, visto_em) AS primeira_publicacao, min(visto_em) AS primeira_vista_em,
       arg_min(carga_inicial, visto_em) AS primeira_e_carga_inicial,
       arg_max(preco_medio, visto_em) AS publicacao_atual, max(visto_em) AS atual_vista_em,
       count(*) - 1 AS revisoes
FROM preco_distribuicao_publicacao
GROUP BY ALL;

-- Placar: cada versão de estimativa comparada com o valor que a ANP publicou depois (primeira publicação
-- e atual). erro_* = estimado - oficial, em R$ por unidade.
CREATE OR REPLACE VIEW v_placar_estimativa AS
SELECT e.versao, v.gerado_em, v.corte, e.semana_inicio, e.semana_fim, e.local_id, l.nivel, l.nome AS local_nome,
       e.produto_id, e.semanas_sem_dado, e.metodo, e.preco_estimado,
       p.primeira_publicacao, p.primeira_vista_em, p.publicacao_atual, p.revisoes,
       e.preco_estimado - p.primeira_publicacao AS erro_primeira,
       e.preco_estimado - p.publicacao_atual    AS erro_atual,
       abs(e.preco_estimado - p.primeira_publicacao) <= 0.05 * p.primeira_publicacao AS dentro_5pct
FROM preco_distribuicao_estimado e
JOIN estimativa_versao v USING (versao, produto_id)
JOIN v_distribuicao_publicacoes p USING (semana_inicio, local_id, produto_id)
JOIN local l USING (local_id);
