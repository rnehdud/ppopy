def scoped_request(facts, cards, instance, site):
    return {'mode':'development_preview','project':'Poppy','data_kind':'local_review','population':'adult',
            'body_site':site,'product_instance_id':instance,'facts':facts,'card_ids':cards}
