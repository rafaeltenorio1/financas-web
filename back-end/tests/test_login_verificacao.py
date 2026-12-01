from datetime import timedelta

from sqlalchemy import func, select, update

from apoio import cadastrar, login, marcar_verificado


async def _envelhecer_tokens(db, minutos):
    from models.token_email import TokenEmail

    atras = timedelta(minutes=minutos)
    await db.execute(
        update(TokenEmail).values(
            criado_em=TokenEmail.criado_em - atras, expira_em=TokenEmail.expira_em - atras
        )
    )
    await db.commit()


async def test_login_sem_email_confirmado_responde_403_sem_sessao(client, caixa):
    await cadastrar(client, verificado=False)

    resposta = await login(client)

    assert resposta.status_code == 403
    assert resposta.json()["detail"]["codigo"] == "email_nao_verificado"
    assert resposta.json()["detail"]["mensagem"] == "Confirme seu e-mail para entrar."
    assert "sessao" not in resposta.cookies
    assert "desafio_2fa" not in resposta.cookies
    assert (await client.get("/auth/me")).status_code == 401


async def test_login_logo_depois_do_cadastro_nao_reenvia(client, caixa):
    await cadastrar(client, verificado=False)
    await caixa.esvaziar()

    resposta = await login(client)

    assert resposta.json()["detail"]["reenviado"] is False
    assert await caixa.recebidos() == []


async def test_login_depois_do_intervalo_reenvia_o_link(client, caixa, db):
    from utils.config import settings

    await cadastrar(client, verificado=False)
    antigo = await caixa.token_enviado("ana@example.com")
    await caixa.esvaziar()
    await _envelhecer_tokens(db, settings.TOKEN_INTERVALO_ENVIO_MIN)

    resposta = await login(client)

    assert resposta.json()["detail"]["reenviado"] is True
    assert await caixa.assuntos() == ["Confirme seu e-mail"]
    novo = await caixa.token_enviado("ana@example.com")
    assert novo != antigo
    assert (await client.post("/auth/verificar-email", json={"token": antigo})).status_code == 400
    assert (await client.post("/auth/verificar-email", json={"token": novo})).status_code == 200


async def test_logins_seguidos_reenviam_no_maximo_um_link(client, caixa, db):
    from utils.config import settings

    await cadastrar(client, verificado=False)
    await caixa.esvaziar()
    await _envelhecer_tokens(db, settings.TOKEN_INTERVALO_ENVIO_MIN)

    reenvios = [(await login(client)).json()["detail"]["reenviado"] for _ in range(3)]

    assert reenvios == [True, False, False]
    assert await caixa.assuntos() == ["Confirme seu e-mail"]


async def test_senha_errada_sem_email_confirmado_continua_401_generico(client, caixa):
    await cadastrar(client, verificado=False)
    await caixa.esvaziar()

    resposta = await login(client, senha="senha-errada-000")

    assert resposta.status_code == 401
    assert resposta.json()["detail"] == "E-mail ou senha inválidos."
    assert await caixa.recebidos() == []


async def test_depois_de_confirmar_o_login_entra(client, caixa):
    await cadastrar(client, verificado=False)
    token = await caixa.token_enviado("ana@example.com")
    assert (await login(client)).status_code == 403

    assert (await client.post("/auth/verificar-email", json={"token": token})).status_code == 200
    resposta = await login(client)

    assert resposta.status_code == 200
    assert (await client.get("/auth/me")).status_code == 200


async def test_senha_certa_sem_confirmacao_nao_conta_como_tentativa(client, caixa, db):
    from models.log_tentativa import LogTentativa
    from utils.config import settings

    await cadastrar(client, verificado=False)

    respostas = [await login(client) for _ in range(settings.LOGIN_MAX_FALHAS + 1)]

    assert {r.status_code for r in respostas} == {403}
    total = await db.scalar(
        select(func.count()).select_from(LogTentativa).where(LogTentativa.email_tentativa == "ana@example.com")
    )
    assert total == 0


async def test_conta_bloqueada_responde_429_antes_do_403(client, caixa):
    from utils.config import settings

    await cadastrar(client, verificado=False)
    for _ in range(settings.LOGIN_MAX_FALHAS):
        await login(client, senha="senha-errada-000")

    resposta = await login(client)

    assert resposta.status_code == 429


async def test_com_2fa_e_sem_confirmacao_nao_cria_desafio(client, caixa, db):
    from models.desafio_2fa import Desafio2FA
    from models.usuario import Usuario

    await cadastrar(client, verificado=False)
    await db.execute(update(Usuario).values(totp_ativado_em=func.now()))
    await db.commit()

    resposta = await login(client)

    assert resposta.status_code == 403
    assert await db.scalar(select(func.count()).select_from(Desafio2FA)) == 0


async def test_email_confirmado_nao_muda_o_login(client):
    await cadastrar(client)

    resposta = await login(client)

    assert resposta.status_code == 200
    assert "sessao" in resposta.cookies


async def test_migracao_encerra_so_as_sessoes_sem_email_confirmado(client, db, monkeypatch):
    import importlib.util
    from pathlib import Path

    from sqlalchemy import text

    from models.sessao import Sessao
    from models.usuario import Usuario

    await cadastrar(client)
    await cadastrar(client, email="bia@example.com", nome="Bia")
    assert (await login(client)).status_code == 200
    assert (await login(client, email="bia@example.com")).status_code == 200
    await marcar_verificado("bia@example.com", verificado=False)

    caminho = next(Path(__file__).parents[1].glob("alembic/versions/aad3d171965c_*.py"))
    especificacao = importlib.util.spec_from_file_location("migracao", caminho)
    migracao = importlib.util.module_from_spec(especificacao)
    especificacao.loader.exec_module(migracao)
    comandos = []
    monkeypatch.setattr(migracao.op, "execute", comandos.append, raising=False)
    migracao.upgrade()
    for comando in comandos:
        await db.execute(text(comando))
    await db.commit()

    donos = (
        await db.scalars(select(Usuario.email).join(Sessao, Sessao.id_usuario == Usuario.id_usuario))
    ).all()
    assert donos == ["ana@example.com"]
